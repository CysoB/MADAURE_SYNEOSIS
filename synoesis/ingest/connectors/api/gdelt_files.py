"""GDELT 2.0 through its official files: one every 15 minutes, free and without a key.

The « global knowledge graph » file gives, for each article seen in the world press: address,
title, places, people, organisations. Only what concerns the countries and actors followed by the
user is kept (those of the sheet when nothing is followed), within the cap of the source. GDELT
says which outlet talks about what: it never counts as evidence of a fact."""

from __future__ import annotations

import csv
import html
import io
import logging
import re
import zipfile
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from synoesis.core.geo import country_from_name
from synoesis.ingest.connectors.base import Connector
from synoesis.ingest.core.models import RawItem

log = logging.getLogger(__name__)
ROOT = "https://data.gdeltproject.org/gdeltv2"
MAX_ZIP, MAX_TEXT = 30_000_000, 200_000_000
MAX_FILES = 4  # an hour late at most is caught up in one visit
_STAMP = re.compile(r"/(\d{14})\.gkg\.csv\.zip")
_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
STEP = timedelta(minutes=15)


def files_to_read(latest: str, last: str | None) -> list[str]:
    """Stamps to read, oldest first. Older than an hour, they are left aside and said."""
    end = datetime.strptime(latest, "%Y%m%d%H%M%S")
    if last is None or last >= latest:
        return [] if last else [latest]
    start = max(datetime.strptime(last, "%Y%m%d%H%M%S") + STEP, end - (MAX_FILES - 1) * STEP)
    count = int((end - start) / STEP) + 1
    return [(start + i * STEP).strftime("%Y%m%d%H%M%S") for i in range(count)]


def countries_of(row: list[str]) -> list[str]:
    """« 4#Bamako, Bamako, Mali#ML#... » -> the country, by its name. The most quoted first."""
    names = (place.split("#")[1].rpartition(",")[2] for place in row[9].split(";") if "#" in place)
    found = (country_from_name(n.strip()) for n in names)
    return [c for c, _ in Counter(c for c in found if c).most_common()]


class GDELTFilesConnector(Connector):
    kind = "gdelt_files"
    channel = "bulk"

    def _wanted(self) -> tuple[set[str], list[str]]:
        from synoesis.flow.settings import current
        from synoesis.flow.sources import followed_countries

        follow = current().follow
        countries, actors = followed_countries(follow), [a.casefold() for a in follow.actors]
        if not countries and not actors:
            countries = set(self.cfg.params.get("countries") or [])
        return countries, actors

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        response = self.ctx.get(f"{ROOT}/lastupdate.txt", check_robots=True)
        response.raise_for_status()
        found = _STAMP.search(response.text)
        if found is None:
            raise ValueError("lastupdate.txt: no knowledge graph file")
        last = self.state.get("last_file")
        if self.state.get("left"):  # over the cap last time: the same files, for the rest
            last = self.state.get("before", last)
        stamps = files_to_read(found.group(1), last)
        if last and stamps and stamps[0] > _shift(last, STEP):
            self.state["gap_from"] = last  # shown with the source: not read, not hidden
        else:
            self.state.pop("gap_from", None)
        if stamps:
            self.state["before"] = _shift(stamps[0], -STEP)
        countries, actors = self._wanted()
        for stamp in stamps:
            yield from self._file(stamp, countries, actors)
            self.state["last_file"] = stamp

    def _file(self, stamp: str, countries: set[str], actors: list[str]) -> Iterator[RawItem]:
        response = self.ctx.get(f"{ROOT}/{stamp}.gkg.csv.zip", check_robots=True)
        if response.status_code == 404:  # GDELT skips one now and then
            return
        response.raise_for_status()
        kept = list(self._rows(response.content, countries, actors))
        if not kept:
            return
        # What is kept of the file is the raw object: the whole would be 300 MB a day.
        out = io.StringIO()
        csv.writer(out, delimiter="\t").writerows(row for row, _ in kept)
        raw_ref, sha = self.ctx.store_raw(
            self.cfg.id, out.getvalue().encode(), "text/tab-separated-values", ".tsv"
        )
        seen = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        for row, places in kept:  # the cap is applied with the others, on what is new
            title = _TITLE.search(row[26])
            yield self.item(
                url=row[4],
                title=html.unescape(title.group(1)).strip() if title else row[4],
                published_at=seen,
                country=places[0] if places else None,
                raw_ref=raw_ref,
                sha256=sha,
                metadata={
                    "domain": row[3], "via": "gdelt", "gdelt_countries": places[:8],
                    "gdelt_people": [p for p in row[11].split(";") if p][:12],
                    "gdelt_organisations": [o for o in row[13].split(";") if o][:12],
                },
            )  # fmt: skip

    @staticmethod
    def _rows(
        data: bytes, countries: set[str], actors: list[str]
    ) -> Iterator[tuple[list[str], list[str]]]:
        if len(data) > MAX_ZIP:
            raise ValueError("file larger than expected, not opened")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entry = archive.infolist()[0]
            if entry.file_size > MAX_TEXT:
                raise ValueError("archive larger than expected, not opened")
            text = archive.read(entry).decode("utf-8", "replace")
        for line in text.split("\n"):
            row = line.split("\t")
            # 1: an article of the web; the others are books and broadcasts without address.
            if len(row) < 27 or row[2] != "1" or not row[4].startswith("http"):
                continue
            places = countries_of(row)
            names = f"{row[11]};{row[13]};{row[26]}".casefold()
            if countries & set(places) or any(a in names for a in actors):
                yield row, places


def _shift(stamp: str, by: timedelta) -> str:
    return (datetime.strptime(stamp, "%Y%m%d%H%M%S") + by).strftime("%Y%m%d%H%M%S")
