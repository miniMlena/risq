"""Таблицы универсальных аналитических датасетов, факторного анализа и LLM-объяснений."""

from alembic import op

from app.models import AnalyticalDataset, FactorAnalysisRun, LLMExplanation

revision = "0003_factor_analysis"
down_revision = "0002_market_integration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    # Используем checkfirst=True, так как 0001_initial создаёт все модели при чистой установке.
    AnalyticalDataset.__table__.create(connection, checkfirst=True)
    FactorAnalysisRun.__table__.create(connection, checkfirst=True)
    LLMExplanation.__table__.create(connection, checkfirst=True)


def downgrade() -> None:
    op.drop_table("llm_explanations")
    op.drop_table("factor_analysis_runs")
    op.drop_table("analytical_datasets")
