# Mantle device client

From the repository root, install the client and its shared v4 protocol with uv.

```sh
uv tool install --with ./packages/mantle-protocol ./device
mantle device inventory --json
mantle device enroll --server https://mantle.example --token TOKEN_FROM_MANTLE
mantle device status
mantle device run
```

Enrollment previews the inventory before sending it. Pass comma-separated categories in `--exclude` and use `--yes` to accept the preview in noninteractive installations. The client keeps its registration under `~/.config/mantle` or under `$XDG_CONFIG_HOME/mantle` when set. The OS key store holds the device private key. The fallback uses owner-only files on POSIX systems and user-bound DPAPI protection on Windows.

The client uses system HTTPS trust by default. For a deployment using a private HTTPS CA, pass the CA certificate to `mantle device enroll --tls-ca PATH`. Mantle's device CA establishes the device identity. The HTTPS certificate establishes the server identity.

`mantle device forget` removes the local enrollment and key. Revoke the corresponding device in the Mantle server to invalidate its registration.

The [packaging directory](packaging/) contains a systemd user unit, a launchd agent and a Windows Scheduled Task example. Use the installed `mantle` executable path and the same user account that enrolled the device. For launchd, replace the example home directory before installing the agent. On Windows the task runs `mantle-background`, the same command without a console window; an installation older than 0.3.8 lacks it and the client hides the window itself.

## Device files

Upgrade both the gateway and the client, then restart the client to negotiate `files.v2`. From client 0.3.0 the whole file system is open until you choose folders: `/` on Linux and macOS, every fixed, removable and network drive on Windows. The first `mantle device allow PATH` narrows access to that folder, and `mantle device allow --all` opens everything again. A client that already has a list of folders keeps it. Older clients open nothing by default; run `mantle device allow /` there.

The client can still only reach what its operating system account can read or write. Use an existing directory in place of `PATH`.

```sh
mantle device allow PATH
mantle device exclude PATH/private
mantle device allowed
mantle device allow --all
mantle device unexclude PATH/private
mantle device disallow PATH
```

An exclusion hides a file or subtree even inside an allowed directory. The client also hides its configuration directory and pending transfer files. A broader allowed parent remains in effect after removing a nested grant. Exclusions apply to file operations. Shell commands and local agents run with the operating system account's own access, so grant them separately and carefully.

In the workspace, choose **Files** and an online device. Search names with a case-sensitive glob or UTF-8 content with a regular expression. Saving checks the previous SHA-256 digest and asks for confirmation. See the [file service guide](../docs/development/m4-device-files.md) for limits and sharing.

## Direct copies

From client 0.2.0, two of your devices copy files of 4 MiB or more between themselves when they can reach each other, first over the local network and then over ZeroTier or Tailscale. Otherwise the gateway relays the file. Either device may open the connection, so one of them can sit behind a firewall that blocks incoming connections. The listening port is temporary, uses TLS and closes after the copy.

To update from a newer checkout, stop the client, then run the install command again with `--reinstall` and start the client:

```sh
uv tool install --reinstall --with ./packages/mantle-protocol ./device
```

## Automatic updates

From client 0.3.3 the server hands a newer client to the device over its existing connection. The client checks the signature, unpacks it under `client/` in its configuration directory and changes over when nothing is running. If the new version cannot start or connect within two minutes, the previous one comes back. The original installation is never changed.

```sh
mantle device update
mantle device update --auto off
```

Client 0.3.5 adds `agent.models.v1` (lists the models a local agent offers), `files.delete.v1` (removes library copies that are no longer needed) and the processor name on Linux.

To publish a client, raise the version in `pyproject.toml`, `src/mantle_device/__init__.py` and `uv.lock`, run `release.py --key KEY --out DIR` and point the server's `MANTLE_DEVICE_CLIENT_DIR` at `DIR`. A release that needs a newer third-party package is refused by devices that lack it; those must be updated by hand.

## M3 local model

To offer an on-device Ollama or llama.cpp model, set `MANTLE_DEVICE_LOCAL_MODEL_URL` to a numeric loopback address such as `http://127.0.0.1:11434`. Set `MANTLE_DEVICE_LOCAL_MODEL` to a model installed on the device, such as `qwen3:4b`. Restart the device client to advertise `model.complete` for the owner's background summary and memory jobs.


## Local agents and session context

When both sides negotiate `brief.v1`, the first turn includes a scoped Mantle brief. A resumed ACP session gets only newly recalled items. A failed load starts a fresh session with a full brief and recent task context.

For an adapter that does not support MCP, opt in on this device with the following command. Replace the sample name and command with your adapter.

```sh
mantle device agent add --no-mcp local-adapter -- my-acp-command
```

This mode gives the agent a temporary `.mantle/context.md` inside its approved working directory. The file can contain private memory. Use a private workspace and keep that path out of version control. Mantle refuses an existing file or a redirected folder and removes its own file after the agent exits. An interrupted device process can leave a file behind. Inspect it before reusing the directory. Other agents keep the inline brief and their scoped MCP tools.


## Local diagram previews

A learning illustrator duty can use the bundled Mantle diagram modules when a trusted
Node.js runtime supporting `--permission` and VM modules is on the device PATH.
The tests use Node.js 22. Install Node outside the agent's working directory.
No extra npm packages are needed.

Only a session whose current gateway tools include `mantle.learning.visual.write`
receives the following `mantle.learning.visual.*` tools. The device checks the
catalog again before every call and after each local preview.

| Tool | Input and result |
| --- | --- |
| `ids` | Pass `spec` to inspect element IDs, kinds and components. Pass `recipe` and `data` instead to expand `compare`, `pipeline`, `treeLookup` or `checkEach` and return the spec as well. |
| `check` | Pass `spec` and optionally `explanation` for up to 32 structured issues. |
| `render` | Pass `spec`, optional numeric or boolean `params`, and a zero-based `step` for SVG text. The default is the last step. |
| `sheet` | Pass `spec` and optional `params` for an SVG contact sheet. |
| `submit` | Uses the exact input of `write`. The gateway checks the candidate before owner review. |

Previews run locally with a four-second deadline, a 128 KiB input limit and a
512 KiB worker output limit. Only passive SVG shapes are accepted in this preview
path. PNG and asset uploads are unavailable. If the worker cannot start, the
additional tools are unavailable and other gateway tools keep working.
