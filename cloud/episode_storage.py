"""Transfer exact verified MP3 bytes to website publication storage."""

import hashlib
import re
from tempfile import TemporaryFile

from botocore.exceptions import ClientError

from cloud.publication_storage import S3PublicationStorage


class S3EpisodeStorage(S3PublicationStorage):
    def _verify_object(self, key, artifact, *, target=None):
        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key,
        )
        digest = hashlib.sha256()
        count = 0

        with response["Body"] as stream:
            if response.get("ContentLength") != artifact["bytes"]:
                raise ValueError(f"Audio object size differs: {key}")

            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                count += len(chunk)
                if count > artifact["bytes"]:
                    raise ValueError(f"Audio exceeds its declared size: {key}")
                digest.update(chunk)
                if target is not None:
                    target.write(chunk)

        if (
            count != artifact["bytes"]
            or digest.hexdigest() != artifact["sha256"]
        ):
            raise ValueError(f"Audio bytes differ from verified evidence: {key}")

    def _existing_episode(self, key, artifact):
        try:
            self._verify_object(key, artifact)
        except ClientError as error:
            if (
                error.response.get("ResponseMetadata", {}).get(
                    "HTTPStatusCode"
                ) == 404
                and error.response.get("Error", {}).get("Code")
                in {"NoSuchKey", "404", "NotFound"}
            ):
                return False
            raise
        return True

    def preserve_episode(
        self, *, run_id, attempt_id, artifact, preview=True
    ):
        """Caller supplies the MP3 artifact from fresh completion verification."""
        if not isinstance(run_id, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{3}", run_id
        ):
            raise ValueError("Invalid run ID")
        if not isinstance(attempt_id, str) or not re.fullmatch(
            r"[0-9a-f]{32}", attempt_id
        ):
            raise ValueError("Invalid audio attempt ID")
        if type(preview) is not bool:
            raise TypeError("preview must be a boolean")

        source = (
            f"runs/{run_id}/audio/attempts/{attempt_id}/render/episode.mp3"
        )
        if (
            not isinstance(artifact, dict)
            or artifact.get("key") != source
            or type(artifact.get("bytes")) is not int
            or artifact["bytes"] <= 0
            or not isinstance(artifact.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"])
        ):
            raise ValueError("Invalid verified MP3 artifact")

        destination = (
            f"published/content/episodes/{run_id}/{attempt_id}/"
            f"episode-{run_id}.mp3"
        )

        # Check exact published bytes, rather than trusting object metadata.
        if self._existing_episode(destination, artifact):
            return "unchanged"

        # Temporary storage keeps large MP3s out of memory and is removed
        # automatically. Hash the complete source before permitting upload.
        with TemporaryFile(mode="w+b") as temporary:
            self._verify_object(source, artifact, target=temporary)
            if preview:
                return "would_create"

            temporary.seek(0)
            try:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=destination,
                    Body=temporary,
                    ContentType="audio/mpeg",
                    CacheControl="no-store",
                    IfNoneMatch="*",
                )
            except ClientError as error:
                status = error.response.get(
                    "ResponseMetadata", {}
                ).get("HTTPStatusCode")
                if status != 412:
                    raise

                # Another publisher may have created it after our first read.
                # Accept identical bytes; propagate missing/access errors.
                self._verify_object(destination, artifact)
                return "unchanged"

        return "created"