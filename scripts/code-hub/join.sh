#!/bin/sh
# Prepare this device for the code hub (m32 §4.18.1): own key, own ssh settings, nothing else changed.
#   join.sh HOST PORT 'ssh-ed25519 AAAA…'     (the hub's host key, so nobody can stand in for it)
# Prints the public key to register with `mantle-code-hub key`. Safe to run again.
set -eu
[ $# = 3 ] || { sed -n '2,4s/^# \{0,1\}//p' "$0"; exit 2; }
D=${XDG_CONFIG_HOME:-$HOME/.config}/mantle-code
umask 077; mkdir -p "$D"
[ -f "$D/key" ] || ssh-keygen -q -t ed25519 -N '' -C mantle-code -f "$D/key"
echo "mantle-code $3" > "$D/known_hosts"
cat > "$D/ssh_config" <<C
Host mantle-code
  HostName $1
  Port $2
  User git
  HostKeyAlias mantle-code
  IdentityFile $D/key
  IdentitiesOnly yes
  UserKnownHostsFile $D/known_hosts
  StrictHostKeyChecking yes
  BatchMode yes
  ConnectTimeout 15
C
echo "ssh -F $D/ssh_config" > "$D/ssh_command"
cat "$D/key.pub"
