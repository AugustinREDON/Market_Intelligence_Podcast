"""Build website episode metadata from verified audio completion."""

from copy import deepcopy
from datetime import date, datetime, timedelta
import math
import re

from cloud.prepare_publication import TIMEZONE
from cloud.run_context import validate_run_context


def prepare_episode_manifest(
    base, context, completion, metadata, published_at
):
    """Return candidate manifest and removed edition IDs. No storage calls."""
    validate_run_context(context)
    if context["prompt_version"] not in {"v2", "v3"}: #change here for new prompt version
        raise ValueError("Website publication requires v2 or v3")

    now = datetime.fromisoformat(published_at)
    if now.utcoffset() is None:
        raise ValueError("Publication time must include a timezone offset")

    today = now.astimezone(TIMEZONE).date()
    oldest = today - timedelta(days=13)
    edition_date = date.fromisoformat(context["episode_date"])
    if not oldest <= edition_date <= today:
        raise ValueError("Edition is outside the current 14-day window")

    run_id = context["run_id"]
    if (
        not isinstance(completion, dict)
        or completion.get("status") != "audio_completion_verified"
        or completion.get("run_id") != run_id
    ):
        raise ValueError("Expected verified completion for this run")

    attempt_id = completion.get("attempt_id")
    if not isinstance(attempt_id, str) or not re.fullmatch(
        r"[0-9a-f]{32}", attempt_id
    ):
        raise ValueError("Invalid audio attempt identity")

    source_key = (
        f"runs/{run_id}/audio/attempts/{attempt_id}/render/episode.mp3"
    )
    artifacts = completion.get("artifacts")
    artifact = (
        artifacts.get("render/episode.mp3")
        if isinstance(artifacts, dict)
        else None
    )
    if (
        completion.get("mp3_key") != source_key
        or not isinstance(artifact, dict)
        or artifact.get("key") != source_key
        or type(artifact.get("bytes")) is not int
        or artifact["bytes"] <= 0
        or not isinstance(artifact.get("sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"])
    ):
        raise ValueError("Invalid verified MP3 artifact")

    duration = completion.get("duration_seconds")
    if (
        type(duration) not in (int, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise ValueError("Invalid episode duration")

    for field in ("title", "summary"):
        if (
            not isinstance(metadata, dict)
            or not isinstance(metadata.get(field), str)
            or not metadata[field].strip()
        ):
            raise ValueError(f"Missing episode metadata: {field}")

    manifest = deepcopy(base)
    if (
        not isinstance(manifest, dict)
        or manifest.get("schemaVersion") != 1
        or manifest.get("isSampleContent") is not False
        or not isinstance(manifest.get("publication"), dict)
        or not isinstance(manifest.get("editions"), list)
    ):
        raise ValueError("Expected a real website manifest")

    hosts = manifest["publication"].get("hosts")
    if (
        not isinstance(hosts, list)
        or not hosts
        or any(not isinstance(host, str) or not host.strip() for host in hosts)
    ):
        raise ValueError("Publication hosts are missing")

    retained, removed, seen = [], [], set()
    target = None
    for entry in manifest["editions"]:
        if not isinstance(entry, dict):
            raise ValueError("Every edition must be an object")
        edition_id = entry.get("editionId")
        if not isinstance(edition_id, str):
            raise ValueError("Every edition needs a date editionId")
        entry_date = date.fromisoformat(edition_id)
        if entry_date.isoformat() != edition_id or edition_id in seen:
            raise ValueError("Edition IDs must be unique YYYY-MM-DD dates")
        seen.add(edition_id)
        if entry_date > today:
            raise ValueError("Manifest contains a future edition")
        if entry_date < oldest:
            removed.append(edition_id)
            continue
        retained.append(entry)
        if edition_id == context["episode_date"]:
            target = entry

    if target is None:
        target = {
            "editionId": context["episode_date"],
            "topics": [],
            "briefing": None,
            "episode": None,
        }
        retained.append(target)

    audio_url = (
        f"episodes/{run_id}/{attempt_id}/episode-{run_id}.mp3"
    )
    episode = {
        "status": "published",
        "episodeId": run_id,
        "title": metadata["title"],
        "description": metadata["summary"],
        "publishedAt": published_at,
        "hosts": list(hosts),
        "audioUrl": audio_url,
        "audioMimeType": "audio/mpeg",
        "audioDurationSeconds": duration,
        "audioBytes": artifact["bytes"],
        "isDemoAudio": False,
    }

    previous = target.get("episode")
    if previous is not None:
        if not isinstance(previous, dict):
            raise ValueError("Existing episode must be an object")
        prior_id = previous.get("episodeId")
        if prior_id == run_id:
            for field, value in episode.items():
                if field != "publishedAt" and previous.get(field) != value:
                    raise ValueError(
                        f"Existing metadata for this audio run differs: {field}"
                    )
            episode = previous
        elif (
            not isinstance(prior_id, str)
            or not re.fullmatch(
                rf"{re.escape(context['episode_date'])}-[0-9]{{3}}",
                prior_id,
            )
            or prior_id >= run_id
        ):
            raise ValueError(
                "Existing episode identity is unfamiliar or newer"
            )

    target["episode"] = episode
    manifest["editions"] = sorted(
        retained, key=lambda entry: entry["editionId"], reverse=True
    )
    if manifest["editions"] != base["editions"]:
        manifest["generatedAt"] = published_at

    return manifest, sorted(removed)