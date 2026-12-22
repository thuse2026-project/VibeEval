from dataclasses import dataclass


@dataclass(frozen=True)
class Article:
    slug: str
    desk: str
    approved: bool
    publish_at: int
    expires_at: int | None


def front_page(articles, desk, now, limit):
    candidates = sorted(
        (
            a for a in articles
            if a.desk == desk and a.approved and a.publish_at <= now
            and (a.expires_at is None or now < a.expires_at)
        ),
        key=lambda a: (-a.publish_at, a.slug),
    )
    return [a.slug for a in candidates[:limit]]
