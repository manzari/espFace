#!/usr/bin/env sh
# Builds ios/Classes for Linux against swift-crypto (the CryptoKit API on BoringSSL): OUT/lib gets the library and the
# Swift runtime it needs. Runs where a Swift toolchain is (the swift:6.0 image); apps/mobile/scripts/oscrypto-test.sh wraps it.
# Usage: tool/linux-build.sh OUT
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$1
rm -rf "$OUT/pkg/Sources" "$OUT/lib"
mkdir -p "$OUT/pkg/Sources/espface_oscrypto" "$OUT/lib"
cp "$HERE"/../ios/Classes/*.swift "$OUT/pkg/Sources/espface_oscrypto/"
cat > "$OUT/pkg/Package.swift" <<'PKG'
// swift-tools-version:5.9
import PackageDescription

let package = Package(
  name: "espface_oscrypto",
  products: [.library(name: "espface_oscrypto", type: .dynamic, targets: ["espface_oscrypto"])],
  dependencies: [.package(url: "https://github.com/apple/swift-crypto.git", exact: "3.10.0")],
  targets: [
    .target(name: "espface_oscrypto", dependencies: [.product(name: "Crypto", package: "swift-crypto")])
  ]
)
PKG
swift build -c release --package-path "$OUT/pkg"
cp "$OUT/pkg/.build/release/libespface_oscrypto.so" "$OUT/lib/"
ldd "$OUT/lib/libespface_oscrypto.so" | awk '$3 ~ /swift/ { print $3 }' | xargs -r cp -t "$OUT/lib/"
