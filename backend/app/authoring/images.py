"""Package a verified text snapshot into a local, immutable Python image.

No Dockerfile, install hook, project command, host bind mount or network access.
Base images are operator-supplied by digest and never selected by a package.
"""

import hashlib
import io
import re
import tarfile
from pathlib import PurePosixPath
from uuid import uuid4

from app.exam_flow.types import digest
from app.stage_resources.types import ResourceSpec, safe_path


def files_hash(files):
    return {
        p: hashlib.sha256(content.encode()).hexdigest()
        for p, content in sorted(files.items())
    }


def validate_files(files, writable):
    if (
        not 1 <= len(files) <= 200
        or len({k.casefold() for k in files}) != len(files)
        or not set(writable) <= files.keys()
        or len(writable) != len(set(writable))
        or sum(len(s.encode()) for s in files.values()) > 8 * 1024**2
    ):
        raise ValueError("invalid snapshot size or paths")
    for name, text in files.items():
        if (
            not safe_path(name)
            or len(name) > 240
            or "\x00" in text
            or len(text.encode()) > 1048576
            or name.endswith(".vibeeval-save")
            or any(p.as_posix() in files for p in PurePosixPath(name).parents)
        ):
            raise ValueError("invalid workspace entry")


def workspace_archive(files, writable):
    validate_files(files, writable)
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        directories = {
            parent
            for path in files
            for parent in PurePosixPath("workspace", path).parents
            if parent.parts
        }
        for folder in sorted(directories):
            item = tarfile.TarInfo(folder.as_posix() + "/")
            item.type = tarfile.DIRTYPE
            item.mode = 0o755
            tar.addfile(item)
        for path, value in sorted(files.items()):
            item = tarfile.TarInfo("workspace/" + path)
            data = value.encode()
            item.size = len(data)
            item.mode = 0o444
            if path in writable:
                item.uid = item.gid = 1000
                item.mode = 0o644
            tar.addfile(item, io.BytesIO(data))
    return out.getvalue()


def image_binding(image, base, files, writable):
    """Seal an immutable image with the exact payload used to create it."""
    archive = hashlib.sha256(workspace_archive(files, writable)).hexdigest()
    return {"image": image, "seal": digest([image, base, archive])}


def resumed_image(engine, binding, base, files, writable):
    """Only a worker checkpoint can supply the image for an exact resume."""
    from docker.errors import ImageNotFound

    if not isinstance(binding, dict):
        return None
    image = binding.get("image")
    if (
        not isinstance(image, str)
        or not re.fullmatch("sha256:[a-f0-9]{64}", image)
        or image_binding(image, base, files, writable) != binding
    ):
        return None
    try:
        local = engine.images.get(image)
    except ImageNotFound:
        return None
    if local.id != image:
        raise ValueError("snapshot image identity mismatch")
    return image


def create_image(engine, base, files, writable):
    payload = workspace_archive(files, writable)
    if (
        not re.fullmatch("sha256:[a-f0-9]{64}", base)
        or engine.images.get(base).id != base
    ):
        raise ValueError("unknown runtime image")
    if engine.images.get(base).attrs["Config"].get("Volumes"):
        raise ValueError("runtime base declares volumes")
    # Workspace identity checks require exactly the two per-session labels.
    if engine.images.get(base).attrs["Config"].get("Labels"):
        raise ValueError("runtime base must not inject per-container labels")
    container = engine.containers.create(
        base,
        ["sleep", "infinity"],
        name="vbe-build-" + uuid4().hex,
        entrypoint=[],
        network_mode="none",
        runtime="runsc",
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        user="1000:1000",
    )
    try:
        if not container.put_archive("/", payload):
            raise RuntimeError("cannot install snapshot")
        # Commit a never-started container. Reuse its ID for trial and publication.
        image = container.commit(pause=False)
        if not re.fullmatch("sha256:[a-f0-9]{64}", image.id):
            raise ValueError("must publish by digest")
        return image.id
    finally:
        container.remove()


def specification(image, files, writable):
    validate_files(files, writable)
    hashes = files_hash(files)
    return ResourceSpec(
        task_version="auth-" + digest([image, hashes, sorted(writable)]),
        image_ref=image,
        files=tuple(sorted(files)),
        writable=tuple(sorted(writable)),
        file_sha256={p: sha for p, sha in hashes.items() if p not in writable},
    )
