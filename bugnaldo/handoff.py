"""Entrega assistida em arquivo local. Nunca aplica o patch na origem."""

import hashlib
import os
import secrets
import stat

from . import appraisal, combined, independent, patches
from .revision import digest


def _publish_local(folder, name, data):
    # Uma interrupção pode deixar um temporário privado, nunca um patch final parcial.
    temp = ".bugnaldo-" + secrets.token_hex(16)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    except FileExistsError:
        raise ValueError("A saída já existe. Escolha um arquivo novo.") from None
    finally:
        os.unlink(temp, dir_fd=folder)


def _match(folder, name, data):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size != len(data)
            or stream.read(len(data) + 1) != data
        ):
            raise ValueError("O arquivo não corresponde ao patch desta revisão.")


def _review(root, current, assessment, receipt):
    rows = appraisal.records(root, current.index)
    if not rows or rows[-1]["status"] != "passed" or rows[-1]["revision"] != assessment.revision:
        raise ValueError("Falta um parecer independente favorável para a candidata. Confira batch ai-review.")
    row = rows[-1]
    packet = independent.packet(current, assessment)
    if row["packet"] != digest(packet) or row["fingerprint"] != receipt["fingerprint"]:
        raise ValueError("O parecer não corresponde à candidata.")
    result = independent.validate(packet, row["result"])
    if result["outcome"] != "passed":
        raise ValueError("O parecer não recomenda a entrega.")
    return row


def deliver(a, repo, root, out, refresh):
    if out.is_relative_to(root) or out.suffix != ".patch" or not out.parent.is_dir():
        raise ValueError("Use um arquivo .patch fora do lote, em uma pasta existente.")
    if not a.check and os.path.lexists(out):
        raise ValueError("A saída já existe. Escolha um arquivo novo ou use --check.")
    current = refresh()
    assessment, receipt = appraisal.tested(root, current, a.expect)
    review = _review(root, current, assessment, receipt)
    data = patches.build(repo, assessment.base, assessment.changes)
    summary = {
        "revision": assessment.revision,
        "base": assessment.base,
        "out": str(out),
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "files": assessment.report["files"],
        "warnings": assessment.report["findings"],
        "omitted": assessment.report["omitted"],
        "review": {"channel": review["channel"], "instance": review["instance"], **review["result"]},
        "tests": [
            {"command_id": r["command_id"], "classification": r["classification"]}
            for r in combined.last_runs(receipt)
        ],
    }
    proposal = digest([summary, receipt, review])
    if a.approve is not None and a.approve != proposal:
        raise ValueError("A proposta mudou. Confira novamente a prévia da entrega.")
    # A aprovação é específica da revisão, das provas, do nome e dos bytes do patch.
    combined._confirmed(refresh(), assessment.revision)
    if receipt != assessment.open(required=True) or review != _review(root, current, assessment, receipt):
        raise ValueError("Os testes ou o parecer mudaram durante a conferência.")
    patches.check_origin(repo, assessment.base, data)
    status = "preview"
    if a.approve or a.check:
        directory = os.open(out.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if a.check:
                _match(directory, out.name, data)
                status = "checked"
            else:
                _publish_local(directory, out.name, data)
                status = "exported"
        finally:
            os.close(directory)
    return dict(summary, proposal=proposal, status=status, verified=False, applied=False)
