"""The images of market listings: downloaded when a source syncs, checked against the signed
index, stored once by SHA-256, and served from EpicStaff's own origin.

Browsing the Store never reaches a market: a viewer's address, browser and timing stay with
EpicStaff, an image cannot be swapped by whoever holds the market's host without its key (the
index signs each image's hash and size), and the Store keeps its images while the market is down.
"""

import io
import time
from dataclasses import dataclass
from datetime import timedelta

from botocore.exceptions import BotoCoreError, ClientError
from django.db import DatabaseError
from django.db.models import CharField, F, Func
from django.utils import timezone
from epicstaff_plugin.contracts.market import (
    IconReference,
    MediaKind,
    MediaReference,
    ScreenshotReference,
)
from epicstaff_plugin.market_media import media_problem, media_type_of
from pydantic import TypeAdapter, ValidationError
from utils.logger import logger

from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError
from plugins.market.market_fetcher import FILE_DEADLINE_SECONDS, FetchBudget, MarketFetcher
from plugins.market.market_network_access import network_access_for
from plugins.market.market_read_token import read_credential_for
from plugins.market.market_url import MarketUrl
from plugins.models import (
    MarketFailureCode,
    MarketListing,
    MarketMedia,
    MarketMediaRefusal,
    MarketSource,
)
from plugins.models.market import MAX_MEDIA_REFUSAL_REASON_LENGTH, store_listing_filter
from plugins.packages.package_store import PackageFileMissingError, get_package_store

# What the package bucket raises when it cannot be reached or refuses a request.
MEDIA_STORAGE_ERRORS = (BotoCoreError, ClientError, OSError)
# What refreshing the images after a sync or a removal may fail with that is not a bug: the
# bucket, the database, or a source address refused (`MarketError`). Callers log these and go on.
MEDIA_REFRESH_ERRORS = (*MEDIA_STORAGE_ERRORS, DatabaseError, MarketError)
_MEBIBYTE = 1024 * 1024
MEDIA_STORAGE_PREFIX = "market-media/"
# What one run may download. A sync runs it within the background job, after the listings are
# stored; what does not fit is downloaded by the next sync.
MAX_MEDIA_SECONDS_PER_RUN = 120.0
MAX_MEDIA_FILES_PER_RUN = 500
MAX_MEDIA_BYTES_PER_RUN = 128 * _MEBIBYTE
# What one source's images may take in the bucket, counted over the images its listings name.
MAX_MEDIA_BYTES_PER_SOURCE = 256 * _MEBIBYTE
# A refused image is not asked for again before this has passed.
REFUSED_MEDIA_RETRY_AFTER = timedelta(days=1)

_REFERENCE_OF_KIND: dict[MediaKind, TypeAdapter] = {
    "icon": TypeAdapter(IconReference),
    "screenshot": TypeAdapter(ScreenshotReference),
}


@dataclass(frozen=True)
class WantedImage:
    """An image a listing names, with the kind whose rules its bytes must follow."""

    kind: MediaKind
    reference: MediaReference


@dataclass(frozen=True)
class MediaRun:
    """What one `fetch_missing` did: images stored, refused, and left for the next run."""

    stored: int = 0
    refused: int = 0
    left: int = 0


@dataclass(frozen=True)
class StoredImage:
    media_type: str
    data: bytes


class MarketMediaService:
    """Download, check, store, clean up and open the images market listings name.

    Deployment-wide like the listings: an image belongs to no organization, and one shared by
    several sources is stored once.

    Args:
        store: The package bucket; `get_package_store()` on first use by default, so a run with
            nothing to download or delete never builds a storage client.
        clock: What the run's time limit is counted on.
    """

    def __init__(self, store=None, clock=time.monotonic):
        self._store = store
        self._clock = clock

    def fetch_missing(self, source: MarketSource, seconds: float) -> MediaRun:
        """Download the images the source's store listings name that are not stored yet.

        Icons first, then screenshots, in the order the listings name them. An image is used
        only if the download is exactly the size the index lists, hashes to its SHA-256 and is
        in the format its kind allows (`market_media.media_problem`); the content type it is
        served with comes from its path, checked against those bytes. Downloads go through
        `MarketFetcher`: public addresses only, no redirect, no compression, no proxy; a
        private source's read token goes with each, as with every request to its market (a
        market may serve its images without asking for it). Once stored, an image is served
        from EpicStaff by its SHA-256 without login, for private markets too.

        A run stops at `seconds`, `MAX_MEDIA_FILES_PER_RUN`, `MAX_MEDIA_BYTES_PER_RUN` or
        `MAX_MEDIA_BYTES_PER_SOURCE`, whichever comes first; the next run continues. An image
        that fails is logged at warning level and recorded as refused by this source, which
        asks for it at most once a day; it fails nothing else, and another source naming the
        same hash still downloads it. This source's refusals of hashes its listings no longer
        name are deleted.

        Raises:
            MarketError: `market_url_refused`: the source's address is plain http and plugin
                development mode is off; `market_access_denied`: its read token can no longer
                be decrypted; `market_internal_network_disabled`: the source is on the internal
                network and the server no longer allows it. Nothing is downloaded.
        """
        wanted = self._wanted(source)
        sha256s = [image.reference.sha256 for image in wanted]
        MarketMediaRefusal.objects.filter(source=source).exclude(sha256__in=sha256s).delete()
        if not wanted:
            return MediaRun()
        stored = dict(MarketMedia.objects.filter(sha256__in=sha256s).values_list("sha256", "size"))
        refused = set(
            MarketMediaRefusal.objects.filter(
                source=source,
                sha256__in=sha256s,
                attempted_at__gt=timezone.now() - REFUSED_MEDIA_RETRY_AFTER,
            ).values_list("sha256", flat=True)
        )
        stored_bytes = sum(stored.values())
        missing = [
            image
            for image in wanted
            if image.reference.sha256 not in stored and image.reference.sha256 not in refused
        ]
        if not missing:
            return MediaRun()
        url = MarketUrl.parse(source.base_url, allow_http=development_mode_on())
        budget = FetchBudget(
            operation_seconds=seconds,
            file_seconds=min(FILE_DEADLINE_SECONDS, seconds),
            clock=self._clock,
        )
        stored = refused = files = run_bytes = 0
        with MarketFetcher(
            budget=budget,
            credential=read_credential_for(source, url),
            access=network_access_for(source),
        ) as fetcher:
            for position, image in enumerate(missing):
                size = image.reference.size
                if (
                    files == MAX_MEDIA_FILES_PER_RUN
                    or run_bytes + size > MAX_MEDIA_BYTES_PER_RUN
                    or stored_bytes + size > MAX_MEDIA_BYTES_PER_SOURCE
                ):
                    return MediaRun(stored, refused, len(missing) - position)
                files += 1
                run_bytes += size
                try:
                    data = fetcher.fetch(url.media_url(image.reference.path), size)
                except MarketError as error:
                    if budget.operation_exhausted:
                        # The run's time ran out (the fetcher refuses to start a file once it
                        # has): not the image's fault, so it is asked for again next run.
                        return MediaRun(stored, refused, len(missing) - position)
                    self._refuse(source, image, _download_problem(error, image.reference))
                    refused += 1
                    continue
                problem = media_problem(image.kind, image.reference, data)
                if problem is not None:
                    self._refuse(source, image, f"the image {problem}")
                    refused += 1
                    continue
                self._keep(image.reference, data)
                stored += 1
                stored_bytes += size
        return MediaRun(stored, refused, 0)

    def collect_unreferenced(self) -> int:
        """Delete the images no listing of any source names any more; return how many rows were
        deleted.

        Each stored image's file is deleted first and its row only once the file is gone, so a
        file the bucket fails to delete keeps its row (logged) and the next run tries it again;
        no file is ever left without a row to find it by. Run after a sync and after a source is
        removed.

        Not locked against a concurrent sync: a sync that names an image again just as this run
        found it unreferenced may lose its file to this run (the row stays, re-checked against
        the listings before it is deleted). Serving it then finds the file gone, deletes the row
        (`open`), and the next sync downloads the image again.
        """
        unreferenced = list(
            _unreferenced(MarketMedia.objects.all()).values_list("sha256", flat=True)
        )
        gone = []
        for sha256 in unreferenced:
            try:
                self._bucket().delete(media_storage_key(sha256))
            except MEDIA_STORAGE_ERRORS:
                # One file must not keep the others; its row keeps it for the next run.
                logger.exception(
                    "Could not delete market image {} from the package bucket; the next "
                    "cleanup tries again",
                    sha256,
                )
                continue
            gone.append(sha256)
        deleted, _ = _unreferenced(MarketMedia.objects.filter(sha256__in=gone)).delete()
        return deleted

    def open(self, sha256: str) -> StoredImage | None:
        """Return a stored image with the content type it was checked as, or None.

        None for a hash not stored. A row whose file is gone from the bucket is
        deleted, so the next sync downloads the image again.
        """
        media_type = (
            MarketMedia.objects.filter(sha256=sha256).values_list("media_type", flat=True).first()
        )
        if media_type is None:
            return None
        try:
            stream, _size = self._bucket().open(media_storage_key(sha256))
        except PackageFileMissingError:
            logger.warning("Market image {} is recorded as stored but its file is missing", sha256)
            MarketMedia.objects.filter(sha256=sha256).delete()
            return None
        try:
            return StoredImage(media_type=media_type, data=stream.read())
        finally:
            stream.close()

    def _wanted(self, source: MarketSource) -> list[WantedImage]:
        """The images the source's store listings name, icons first, each hash once."""
        named = list(
            MarketListing.objects.filter(store_listing_filter(), source=source)
            .order_by("plugin_identifier")
            .values_list("entry__icon", "entry__screenshots")
        )
        candidates = [("icon", icon) for icon, _ in named if icon] + [
            ("screenshot", screenshot)
            for _, screenshots in named
            for screenshot in screenshots or []
        ]
        wanted = []
        seen = set()
        for kind, value in candidates:
            try:
                reference = _REFERENCE_OF_KIND[kind].validate_python(value)
            except ValidationError:
                # Validated when it was synced; an entry an older EpicStaff stored is skipped.
                continue
            if reference.sha256 not in seen:
                seen.add(reference.sha256)
                wanted.append(WantedImage(kind, reference))
        return wanted

    def _keep(self, reference: MediaReference, data: bytes) -> None:
        # The file first: a stored row always has its file, while the row is upserted.
        self._bucket().save(media_storage_key(reference.sha256), io.BytesIO(data))
        MarketMedia.objects.bulk_create(
            [
                MarketMedia(
                    sha256=reference.sha256,
                    media_type=media_type_of(reference.path),
                    size=len(data),
                    stored_at=timezone.now(),
                )
            ],
            update_conflicts=True,
            unique_fields=["sha256"],
            update_fields=["media_type", "size", "stored_at"],
        )

    def _refuse(self, source: MarketSource, image: WantedImage, reason: str) -> None:
        logger.warning(
            "Market source {source_id}: {kind} {sha256} refused: {reason}",
            source_id=source.pk,
            kind=image.kind,
            sha256=image.reference.sha256,
            reason=reason,
        )
        MarketMediaRefusal.objects.bulk_create(
            [
                MarketMediaRefusal(
                    source=source,
                    sha256=image.reference.sha256,
                    reason=reason[:MAX_MEDIA_REFUSAL_REASON_LENGTH],
                    attempted_at=timezone.now(),
                )
            ],
            update_conflicts=True,
            unique_fields=["source", "sha256"],
            update_fields=["reason", "attempted_at"],
        )

    def _bucket(self):
        if self._store is None:
            self._store = get_package_store()
        return self._store


def _unreferenced(media):
    """The rows of `media` that no listing of any source names, as icon or as screenshot."""
    referenced_icons = MarketListing.objects.filter(icon_sha256__isnull=False).values("icon_sha256")
    referenced_screenshots = MarketListing.objects.annotate(
        screenshot_sha256=Func(F("screenshot_sha256s"), function="unnest", output_field=CharField())
    ).values("screenshot_sha256")
    return media.exclude(sha256__in=referenced_icons).exclude(sha256__in=referenced_screenshots)


def media_storage_key(sha256: str) -> str:
    return f"{MEDIA_STORAGE_PREFIX}{sha256}"


def _download_problem(error: MarketError, reference: MediaReference) -> str:
    if error.failure_code == MarketFailureCode.FILE_TOO_LARGE:
        return f"the download is more than {reference.size} bytes, the size the index lists"
    # The code first: the message starts with the image's URL, and the log cuts long lines.
    return f"{error.failure_code.value}: {error.message}"
