#!/usr/bin/env bash
# Only listed devices may open this server's apps from the home network.
# Everything else on the same Wi-Fi/LAN is ignored. SSH (port 22) stays open as the way back in.
#
#   sudo homelab-access devices        devices the server has seen, and which are allowed
#   sudo homelab-access add MAC NAME   allow a device
#   sudo homelab-access remove MAC     stop allowing it
#   sudo homelab-access try            turn on for 5 minutes, then undo by itself
#   sudo homelab-access on             turn on, also after a restart
#   sudo homelab-access off            undo everything
#   sudo homelab-access status
#
# The rules sit in the mangle table's PREROUTING chain, before Docker's port forwarding, so they cover
# published Docker ports, host-network containers and ordinary services alike, on IPv4 and IPv6.
# Only physical network cards are filtered: Tailscale, Docker networks and localhost are untouched.
set -Eeuo pipefail

LIST=${HOMELAB_LIST:-/etc/homelab-access.list}
UNIT=/etc/systemd/system/homelab-access.service
SELF=/usr/local/sbin/homelab-access
CHAIN=HOMELAB_ACCESS
TIMER=homelab-access-undo
MAC_RE='^([0-9a-f]{2}:){5}[0-9a-f]{2}$'

die() { echo "Error: $*" >&2; exit 1; }

cards() {   # physical network cards; HOMELAB_IFACES overrides
  if [ -n "${HOMELAB_IFACES:-}" ]; then tr ' ' '\n' <<<"$HOMELAB_IFACES"; return; fi
  local d
  for d in /sys/class/net/*/device; do
    [ -e "$d" ] && basename "$(dirname "$d")"
  done
  return 0
}

norm() { tr 'A-F-' 'a-f:' <<<"$1"; }

macs() {
  [ -f "$LIST" ] || return 0
  local mac rest
  # shellcheck disable=SC2034
  while read -r mac rest || [ -n "$mac" ]; do
    case $mac in ''|'#'*) continue ;; esac
    mac=$(norm "$mac")
    [[ $mac =~ $MAC_RE ]] || die "bad line in $LIST: $mac"
    echo "$mac"
  done <"$LIST"
}

clear_rules() {
  local ipt c
  for ipt in iptables ip6tables; do
    while read -r c; do
      [ -n "$c" ] || continue
      # shellcheck disable=SC2086
      $ipt -w -t mangle -D ${c#-A }
    done < <($ipt -w -t mangle -S PREROUTING | grep -- "-j $CHAIN\$" || true)
    if $ipt -w -t mangle -S "$CHAIN" >/dev/null 2>&1; then
      $ipt -w -t mangle -F "$CHAIN"
      $ipt -w -t mangle -X "$CHAIN"
    fi
  done
}

apply_rules() {
  local allowed ifaces ipt m i
  allowed=$(macs)
  [ -n "$allowed" ] || die "no allowed devices yet. Add one first: homelab-access add MAC NAME"
  ifaces=$(cards)
  [ -n "$ifaces" ] || die "no physical network card found"
  clear_rules
  trap 'clear_rules; echo "Failed, so all rules were removed." >&2' ERR
  for ipt in iptables ip6tables; do
    $ipt -w -t mangle -N "$CHAIN"
    $ipt -w -t mangle -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
    $ipt -w -t mangle -A "$CHAIN" -p tcp --dport 22 -j RETURN        # SSH: the way back in
    $ipt -w -t mangle -A "$CHAIN" -p udp --dport 41641 -j RETURN     # Tailscale's own encrypted traffic
    if [ "$ipt" = iptables ]; then
      $ipt -w -t mangle -A "$CHAIN" -p icmp -j RETURN
      $ipt -w -t mangle -A "$CHAIN" -p udp --sport 67 --dport 68 -j RETURN    # getting an IP address
    else
      $ipt -w -t mangle -A "$CHAIN" -p ipv6-icmp -j RETURN                    # IPv6 cannot work without it
      $ipt -w -t mangle -A "$CHAIN" -p udp --sport 547 --dport 546 -j RETURN
    fi
    for m in $allowed; do
      $ipt -w -t mangle -A "$CHAIN" -m mac --mac-source "$m" -j RETURN
    done
    $ipt -w -t mangle -A "$CHAIN" -j DROP
    for i in $ifaces; do
      $ipt -w -t mangle -I PREROUTING -i "$i" -j "$CHAIN"
    done
  done
  trap - ERR
}

is_on() { local r; r=$(iptables -w -t mangle -S PREROUTING); grep -q -- "-j $CHAIN\$" <<<"$r"; }
stop_timer() { systemctl stop "$TIMER.timer" >/dev/null 2>&1 || true; }
need_installed() { [ -x "$SELF" ] || die "install it first: sudo install -m 755 homelab-access.sh $SELF"; }

[ "$(id -u)" = 0 ] || die "run it with sudo"

case ${1:-} in
  devices)
    allowed=$(macs)
    for i in $(cards); do
      ip neigh show dev "$i" | awk '{for (n = 1; n < NF; n++) if ($n == "lladdr") print $(n+1), $1}'
    done | sort -u | while read -r mac addr; do
      if grep -qx "$mac" <<<"$allowed"; then s=allowed; else s="not allowed"; fi
      printf '%-18s %-12s %s\n' "$mac" "$s" "$addr"
    done
    ;;
  add)
    mac=$(norm "${2:-}"); [[ $mac =~ $MAC_RE ]] || die "usage: homelab-access add aa:bb:cc:dd:ee:ff my-phone"
    current=$(macs)
    if grep -qx "$mac" <<<"$current"; then echo "$mac is already allowed"; exit 0; fi
    shift 2
    echo "$mac $*" >>"$LIST"; chmod 600 "$LIST"
    if is_on; then apply_rules; fi
    echo "Allowed $mac $*"
    ;;
  remove)
    mac=$(norm "${2:-}"); [[ $mac =~ $MAC_RE ]] || die "usage: homelab-access remove aa:bb:cc:dd:ee:ff"
    current=$(macs)
    grep -qx "$mac" <<<"$current" || die "$mac is not on the list"
    if is_on && [ "$(grep -vcx "$mac" <<<"$current")" = 0 ]; then
      die "that is the last allowed device. Add another first, or run: homelab-access off"
    fi
    tmp=$(mktemp "$LIST.XXXXXX")
    awk -v m="$mac" '{k = tolower($1); gsub("-", ":", k); if (k != m) print}' "$LIST" >"$tmp"
    mv "$tmp" "$LIST"
    if is_on; then apply_rules; fi
    echo "Removed $mac. Pages it already has open may keep working until they reconnect."
    ;;
  try)
    need_installed
    [ ! -e "$UNIT" ] || die "already on permanently. Run 'homelab-access off' first"
    stop_timer
    # The undo is scheduled before anything is blocked.
    systemd-run --quiet --collect --unit="$TIMER" --on-active=5min "$SELF" off
    apply_rules
    echo "On for 5 minutes, then it undoes itself. Happy with it? Run: sudo homelab-access on"
    ;;
  on)
    need_installed
    apply_rules
    stop_timer
    cat >"$UNIT" <<EOF
[Unit]
Description=Only listed devices may open this server's apps
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$SELF apply

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --quiet homelab-access.service
    echo "On, also after a restart. Undo with: sudo homelab-access off"
    ;;
  apply) apply_rules ;;    # used by the service at boot
  off)
    clear_rules
    stop_timer
    if [ -e "$UNIT" ]; then
      systemctl disable --quiet homelab-access.service || true
      rm -f "$UNIT"
      systemctl daemon-reload
    fi
    echo "Off. Every device on the network can connect again. Your list is kept in $LIST"
    ;;
  status)
    if is_on; then echo "ON"; else echo "OFF"; fi
    echo "After a restart: $([ -e "$UNIT" ] && echo on || echo off)"
    echo "Network cards: $(cards | tr '\n' ' ')"
    echo "Allowed devices:"; if [ -f "$LIST" ]; then cat "$LIST"; fi
    ;;
  *) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
