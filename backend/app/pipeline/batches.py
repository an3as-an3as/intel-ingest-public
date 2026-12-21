"""Discounted asynchronous classification through Anthropic Message Batches.

Submitted articles stay `pending` and are listed in classify_batch_items, so nothing else picks them
up. Each worker tick checks open batches; ended batches are applied with the same apply_result path
as synchronous calls. Expired, cancelled or errored items are released and retried normally.
Only used when CLASSIFY_BATCH_API=true and the classification provider is Anthropic.
"""
import json
import logging

from jsonschema import Draft202012Validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Article, ClassifyBatchItem
from . import llm

log = logging.getLogger(__name__)


def submit(s: Session, jobs: list[tuple[int, str]], system: str, schema: dict, config: dict, model_label: str) -> str:
    params = {'model': config['model'], 'max_tokens': config['max_tokens'],
              'system': [{'type': 'text', 'text': system, 'cache_control': {'type': 'ephemeral'}}]}
    output_config = {'format': {'type': 'json_schema', 'schema': schema}}
    if config.get('effort'):
        output_config['effort'] = config['effort']
    params['output_config'] = output_config
    batch = llm.client().messages.batches.create(requests=[
        {'custom_id': f'a{aid}', 'params': {**params, 'messages': [{'role': 'user', 'content': prompt}]}}
        for aid, prompt in jobs])
    for aid, _ in jobs:
        s.add(ClassifyBatchItem(article_id=aid, batch_id=batch.id, model=model_label))
    s.flush()
    log.info('submitted classification batch %s with %s articles', batch.id, len(jobs))
    return batch.id


def _parse(message, validator):
    if getattr(message, 'stop_reason', None) in ('refusal', 'max_tokens'):
        raise llm.LLMError(f'batch result stopped: {message.stop_reason}')
    text = ''.join(getattr(b, 'text', '') for b in message.content if getattr(b, 'type', None) == 'text')
    out = json.loads(text)
    if not isinstance(out, dict) or not validator.is_valid(out):
        raise llm.LLMError('Model JSON does not match the classification schema; classification was not applied')
    return out


def collect(s: Session, apply, loose_schema: dict) -> int:
    """Apply finished batches. `apply(article, output, model_label)` writes one result. Returns articles applied."""
    validator = Draft202012Validator(loose_schema)
    applied = 0
    for batch_id in s.scalars(select(ClassifyBatchItem.batch_id).distinct()).all():
        try:
            batch = llm.client().messages.batches.retrieve(batch_id)
        except Exception as error:  # noqa: BLE001 - try again next tick
            log.warning('could not check batch %s: %s', batch_id, error)
            continue
        if batch.processing_status != 'ended':
            continue
        items = {i.article_id: i for i in s.scalars(select(ClassifyBatchItem).where(ClassifyBatchItem.batch_id == batch_id))}
        for result in llm.client().messages.batches.results(batch_id):
            try:
                aid = int(str(result.custom_id).removeprefix('a'))
            except ValueError:
                continue
            item, article = items.get(aid), s.get(Article, aid)
            if item is None or article is None or article.status != 'pending':
                continue
            if result.result.type != 'succeeded':
                continue  # errored / expired / cancelled: released below, retried later
            try:
                apply(article, _parse(result.result.message, validator), item.model)
                applied += 1
            except Exception as error:  # noqa: BLE001 - recorded on the article
                article.status, article.error = 'failed', str(error)[:1000]
        s.execute(delete(ClassifyBatchItem).where(ClassifyBatchItem.batch_id == batch_id))
    s.flush()
    return applied
