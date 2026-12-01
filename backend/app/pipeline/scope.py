"""Shared article scope for feeds, dashboards, trends and summaries."""
from sqlalchemy import and_, or_, select

from ..models import Article, ArticleProfile, ProfileDashboard
from ..source_policy import allowed as source_allowed


def profile_scope(profile_ids):
    return or_(Article.profile_id.in_(profile_ids), Article.id.in_(
        select(ArticleProfile.article_id).where(ArticleProfile.profile_id.in_(profile_ids))))


def dashboard_streams(set_id):
    links = select(ProfileDashboard.profile_id).where(ProfileDashboard.set_id == set_id)
    return or_(~select(ProfileDashboard.profile_id).where(ProfileDashboard.set_id == set_id).exists(),
               profile_scope(links))


def dashboard_scope(set_id):
    """Linked streams, minus sources hidden for this dashboard or everywhere."""
    return and_(dashboard_streams(set_id), source_allowed(set_id))
