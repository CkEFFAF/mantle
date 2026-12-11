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

The [packaging directory](packaging/) contains a systemd user unit, a launchd agent and a Windows Scheduled Task example. Use the installed `mantle` executable path and the same user account that enrolled the device. For launchd, replace the example home directory before installing the agent.

## M3 local model

To offer an on-device Ollama or llama.cpp model, set `MANTLE_DEVICE_LOCAL_MODEL_URL` to a numeric loopback address such as `http://127.0.0.1:11434`. Set `MANTLE_DEVICE_LOCAL_MODEL` to a model installed on the device, such as `qwen3:4b`. Restart the device client to advertise `model.complete` for the owner's background summary and memory jobs.
