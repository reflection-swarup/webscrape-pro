"""Built-in configuration templates.

Two kinds ship with the product:

**Verified demos** are tested against the public scraping-practice sites
(``books.toscrape.com``, ``quotes.toscrape.com``) and run correctly as written.
They are what the Fiverr demo video uses.

**Starting points** encode the *shape* of a common site type -- an e-commerce
grid, a job board, a news index -- using the selectors those sites most often
use. They will rarely run unmodified, because every site names its classes
differently. They exist so a user starts from a filled-in form with the right
fields and types instead of a blank page, then fixes the selectors with
auto-detect or preview. The ``verified`` flag keeps that distinction honest.
"""

from __future__ import annotations

from typing import Any

TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "books-demo",
        "name": "Demo: Book catalogue",
        "description": (
            "Verified against books.toscrape.com. Scrapes title, price, rating, "
            "availability and product URL across paginated catalogue pages."
        ),
        "verified": True,
        "demo_url": "http://books.toscrape.com/catalogue/page-1.html",
        "configuration": {
            "name": "Book catalogue",
            "item_selector": "article.product_pod",
            "fields": [
                {
                    "name": "title",
                    "selector": "h3 a",
                    "type": "text",
                    # The link text is truncated ("A Light in the ..."); the
                    # title attribute carries the full name.
                    "extract": "attribute",
                    "attribute": "title",
                    "required": True,
                },
                {"name": "price", "selector": "p.price_color", "type": "price"},
                {"name": "availability", "selector": "p.instock", "type": "boolean"},
                {
                    "name": "rating",
                    "selector": "p.star-rating",
                    "type": "rating",
                    "extract": "attribute",
                    "attribute": "class",
                },
                {"name": "product_url", "selector": "h3 a", "type": "url"},
                {"name": "image", "selector": "img", "type": "image"},
            ],
            "pagination": {
                "mode": "url_pattern",
                "url_pattern": "http://books.toscrape.com/catalogue/page-{page}.html",
                "start_page": 1,
            },
            "render": "static",
            "dedupe_keys": ["product_url"],
        },
    },
    {
        "key": "quotes-demo",
        "name": "Demo: Quotes with next-link pagination",
        "description": (
            "Verified against quotes.toscrape.com. Demonstrates following a "
            "'Next' link rather than building page URLs."
        ),
        "verified": True,
        "demo_url": "https://quotes.toscrape.com/",
        "configuration": {
            "name": "Quotes",
            "item_selector": "div.quote",
            "fields": [
                {"name": "quote", "selector": "span.text", "type": "text", "required": True},
                {"name": "author", "selector": "small.author", "type": "text"},
                {
                    "name": "tags",
                    "selector": "a.tag",
                    "type": "text",
                    "multiple": True,
                    "separator": ", ",
                },
                {"name": "author_url", "selector": "span a", "type": "url"},
            ],
            "pagination": {"mode": "next_selector", "next_selector": "li.next a"},
            "render": "static",
            "dedupe_keys": ["quote"],
        },
    },
    {
        "key": "ecommerce-grid",
        "name": "E-commerce product grid",
        "description": (
            "Starting point for a product listing page. Adjust the selectors to "
            "match your target shop, or run auto-detect on its category URL."
        ),
        "verified": False,
        "demo_url": None,
        "configuration": {
            "name": "Product listing",
            "item_selector": ".product, .product-item, li.product",
            "fields": [
                {
                    "name": "product_name",
                    "selector": ".product-title, .product-name, h2, h3",
                    "type": "text",
                    "required": True,
                },
                {"name": "price", "selector": ".price, .product-price", "type": "price"},
                {"name": "rating", "selector": ".rating, .stars", "type": "rating"},
                {
                    "name": "availability",
                    "selector": ".availability, .stock",
                    "type": "boolean",
                },
                {"name": "product_url", "selector": "a", "type": "url"},
                {"name": "image", "selector": "img", "type": "image"},
            ],
            "pagination": {"mode": "query_param", "query_param": "page"},
            "render": "auto",
            "dedupe_keys": ["product_url"],
        },
    },
    {
        "key": "job-board",
        "name": "Job board listing",
        "description": (
            "Starting point for job listings: title, company, location, salary "
            "and posting date."
        ),
        "verified": False,
        "demo_url": None,
        "configuration": {
            "name": "Job listings",
            "item_selector": ".job, .job-card, article",
            "fields": [
                {
                    "name": "job_title",
                    "selector": ".job-title, h2, h3",
                    "type": "text",
                    "required": True,
                },
                {"name": "company", "selector": ".company, .employer", "type": "text"},
                {"name": "location", "selector": ".location, .job-location", "type": "text"},
                {"name": "salary", "selector": ".salary, .compensation", "type": "text"},
                {"name": "posted_date", "selector": "time, .date", "type": "date"},
                {"name": "job_url", "selector": "a", "type": "url"},
            ],
            "pagination": {"mode": "query_param", "query_param": "page"},
            "render": "auto",
            "dedupe_keys": ["job_url"],
        },
    },
    {
        "key": "news-index",
        "name": "News / blog index",
        "description": "Starting point for an article index: headline, summary, author, date.",
        "verified": False,
        "demo_url": None,
        "configuration": {
            "name": "Article index",
            "item_selector": "article, .post, .article-card",
            "fields": [
                {
                    "name": "headline",
                    "selector": "h1, h2, h3, .title",
                    "type": "text",
                    "required": True,
                },
                {"name": "summary", "selector": "p, .excerpt, .summary", "type": "text"},
                {"name": "author", "selector": ".author, .byline", "type": "text"},
                {"name": "published_date", "selector": "time, .date", "type": "date"},
                {"name": "article_url", "selector": "a", "type": "url"},
            ],
            "pagination": {"mode": "next_selector", "next_selector": "a.next, .next a"},
            "render": "auto",
            "dedupe_keys": ["article_url"],
        },
    },
    {
        "key": "business-directory",
        "name": "Business directory",
        "description": (
            "Starting point for directory listings. Only scrape directories whose "
            "terms permit it, and review the privacy notes in the README before "
            "collecting contact details."
        ),
        "verified": False,
        "demo_url": None,
        "configuration": {
            "name": "Directory listings",
            "item_selector": ".listing, .result, .card",
            "fields": [
                {
                    "name": "business_name",
                    "selector": ".name, h2, h3",
                    "type": "text",
                    "required": True,
                },
                {"name": "address", "selector": ".address", "type": "text"},
                {"name": "phone", "selector": ".phone, .tel", "type": "text"},
                {"name": "website", "selector": "a.website, a[rel=nofollow]", "type": "url"},
                {"name": "category", "selector": ".category", "type": "text"},
            ],
            "pagination": {"mode": "query_param", "query_param": "page"},
            "render": "auto",
            "dedupe_keys": ["business_name", "address"],
        },
    },
]

_BY_KEY = {template["key"]: template for template in TEMPLATES}


def list_templates() -> list[dict[str, Any]]:
    return [dict(template) for template in TEMPLATES]


def get_template(key: str) -> dict[str, Any] | None:
    template = _BY_KEY.get(key)
    return dict(template) if template else None
