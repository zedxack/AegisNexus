#!/usr/bin/env bash
# TLS material for the reverse proxy (Stage 12a): a LOCAL certificate authority and a server
# certificate signed by it. Nothing leaves this machine. Usage:
#   scripts/gen-certs.sh            create what is missing (CA, server certificate)
#   scripts/gen-certs.sh --renew    issue a new server certificate from the existing CA
#   CERT_HOSTS="aegis.lan,192.168.1.20" scripts/gen-certs.sh --renew    extra names/addresses (SAN)
# Output (gitignored): deploy/certs/ca.pem (give this to browsers and agents), server.pem, server.key,
# and deploy/certs/ca/ca.key (the CA key: never mounted into a container, mode 600).
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=deploy/certs
CA_DAYS=3650
SRV_DAYS=397          # the longest lifetime browsers accept
renew=0; [ "${1:-}" = "--renew" ] && renew=1
umask 077
mkdir -p "$OUT/ca"; chmod 755 "$OUT"; chmod 700 "$OUT/ca"

san="DNS:localhost,DNS:proxy,IP:127.0.0.1,IP:::1,DNS:$(hostname)"
# LAN addresses are NOT guessed (docker bridges would end up in the certificate): list them in CERT_HOSTS.
if [ -n "${CERT_HOSTS:-}" ]; then
  IFS=, read -ra extra <<<"$CERT_HOSTS"
  for h in "${extra[@]}"; do
    h="${h// /}"; [ -n "$h" ] || continue
    if [[ "$h" =~ ^[0-9.]+$ || "$h" == *:* ]]; then san+=",IP:$h"; else san+=",DNS:$h"; fi
  done
fi

if [ ! -f "$OUT/ca/ca.key" ] || [ ! -f "$OUT/ca.pem" ]; then
  openssl ecparam -name prime256v1 -genkey -noout -out "$OUT/ca/ca.key"
  openssl req -x509 -new -key "$OUT/ca/ca.key" -sha256 -days "$CA_DAYS" \
    -subj "/O=AegisNexus local CA/CN=AegisNexus local CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" -out "$OUT/ca.pem"
  renew=1
  echo "gen-certs: created the CA (valid $CA_DAYS days): $OUT/ca.pem"
fi

if [ "$renew" = 1 ] || [ ! -f "$OUT/server.pem" ]; then
  openssl ecparam -name prime256v1 -genkey -noout -out "$OUT/server.key"
  openssl req -new -key "$OUT/server.key" -subj "/O=AegisNexus/CN=aegisnexus" -out "$OUT/server.csr"
  printf '%s\n' "subjectAltName=$san" "basicConstraints=CA:FALSE" \
    "keyUsage=critical,digitalSignature" "extendedKeyUsage=serverAuth" > "$OUT/server.ext"
  openssl x509 -req -in "$OUT/server.csr" -CA "$OUT/ca.pem" -CAkey "$OUT/ca/ca.key" -CAcreateserial \
    -CAserial "$OUT/ca/ca.srl" -days "$SRV_DAYS" -sha256 -extfile "$OUT/server.ext" -out "$OUT/server.pem"
  rm -f "$OUT/server.csr" "$OUT/server.ext"
  # The proxy container runs as the operator's uid (compose: PROXY_UID), so the key stays mode 600.
  chmod 600 "$OUT/server.key"; chmod 644 "$OUT/server.pem" "$OUT/ca.pem"
  echo "gen-certs: server certificate valid $SRV_DAYS days; names: $san"
else
  echo "gen-certs: nothing to do (use --renew to issue a new server certificate)"
fi
openssl verify -CAfile "$OUT/ca.pem" "$OUT/server.pem" >/dev/null
echo "gen-certs: chain verified; expires: $(openssl x509 -in "$OUT/server.pem" -noout -enddate | cut -d= -f2)"
