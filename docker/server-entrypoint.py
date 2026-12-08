"""Arrange private copies of file-backed Compose secrets before dropping privileges."""

import os
import pwd
import sys
from pathlib import Path

from mantle.core.secrets import SecretError, is_secret_filename, load_secrets, read_key_file


def main() -> None:
    account = pwd.getpwnam("mantle")
    sources = Path("/run/mantle-secret-sources")
    destination = Path("/run/mantle-secrets")
    destination.chmod(0o700)
    os.chown(destination, account.pw_uid, account.pw_gid)
    for source in sources.iterdir():
        if not is_secret_filename(source.name):
            continue
        value = read_key_file(source, check_permissions=False)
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
    load_secrets(destination)
    os.execvp(sys.argv[1], sys.argv[1:])


if __name__ == "__main__":
    try:
        main()
    except (OSError, SecretError) as error:
        message = str(error) if isinstance(error, SecretError) else "Cannot install Compose keys."
        raise SystemExit(message) from None
