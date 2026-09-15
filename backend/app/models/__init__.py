"""ORM models.

Importing this package registers every mapper with the declarative ``Base``,
which is what ``init_db()`` and Alembic autogenerate rely on.
"""

from app.models.job import JobStatus, ScrapingJob
from app.models.record import ScrapedRecord
from app.models.scraping_config import ScrapingConfig

__all__ = ["JobStatus", "ScrapedRecord", "ScrapingConfig", "ScrapingJob"]
