"""Arrange private copies of file-backed Compose secrets before dropping privileges."""

import os
import pwd
import sys
from pathlib import Path

from mantle.core.secrets import (
    DEVICE_CA_FILE,
    SecretError,
    is_secret_filename,
    load_data_key,
    load_secrets,
    read_key_file,
    read_secret_file,
)


def main() -> None:
    worker = sys.argv[1:2] == ["--worker"]
    command = sys.argv[2:] if worker else sys.argv[1:]
    account = pwd.getpwnam("mantle")
    sources = Path("/run/mantle-secret-sources")
    destination = Path("/run/mantle-secrets")
    destination.chmod(0o700)
    os.chown(destination, account.pw_uid, account.pw_gid)
    for source in sources.iterdir():
        if worker and source.name.partition(".")[0] != "data_key":
            continue
        if not is_secret_filename(source.name):
            continue
        value = (
            read_secret_file(
                source, max_bytes=8192, check_permissions=False, init_command="init-device-ca"
            )
            if source.name == DEVICE_CA_FILE
            else read_key_file(source, check_permissions=False)
        )
        target = destination / source.name
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(value.get_secret_value())
            os.fchown(output.fileno(), account.pw_uid, account.pw_gid)

    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
    # Libraries such as asyncpg look for ~/.pgpass and ~/.postgresql; keep them away from
    # root's home directory, which the unprivileged account cannot read.
    os.environ.update(HOME=account.pw_dir, USER=account.pw_name, LOGNAME=account.pw_name)
    if worker:
        load_data_key(destination)
    else:
        load_secrets(destination)
    os.execvp(command[0], command)


if __name__ == "__main__":
    try:
        main()
    except (OSError, SecretError) as error:
        message = str(error) if isinstance(error, SecretError) else "Cannot install Compose keys."
        raise SystemExit(message) from None
