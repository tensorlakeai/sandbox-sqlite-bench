#!/bin/sh
# Run inside Debian bookworm (amd64) to bundle identical database binaries.
set -eu
apt-get update
apt-get install -y --no-install-recommends postgresql-15=15.20-0+deb12u1 postgresql-client-15=15.20-0+deb12u1 rocksdb-tools=7.8.3-2 ca-certificates
mkdir -p /out/database-tools/usr/lib/postgresql /out/database-tools/lib /out/database-tools/usr/share/postgresql /out/database-tools/usr/bin
cp -a /usr/lib/postgresql/15 /out/database-tools/usr/lib/postgresql/
cp /usr/bin/db_bench /out/database-tools/usr/bin/
cp -a /usr/share/postgresql/15 /out/database-tools/usr/share/postgresql/
for binary in /out/database-tools/usr/lib/postgresql/15/bin/* /out/database-tools/usr/lib/postgresql/15/lib/*.so /out/database-tools/usr/bin/db_bench; do
    ldd "$binary" | awk '/=> \/|^\s*\// {for (i=1;i<=NF;i++) if ($i ~ /^\//) print $i}'
done | sort -u > /out/database-tools/dependencies.txt
while IFS= read -r library; do
    case "$(basename "$library")" in
        libc.so.*|libm.so.*|libpthread.so.*|libdl.so.*|librt.so.*|libresolv.so.*|ld-linux*) ;;
        *) cp -L "$library" /out/database-tools/lib/ ;;
    esac
done < /out/database-tools/dependencies.txt
dpkg-query -W postgresql-15 postgresql-client-15 rocksdb-tools librocksdb7.8 > /out/database-tools/versions.txt
cd /out/database-tools
find usr lib -type f -exec sha256sum '{}' \; > hashes.txt
tar -C /out -czf /out/database-tools.tar.gz database-tools
