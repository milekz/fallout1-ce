#!/bin/sh
# Uruchamia Fallout Community Edition z danymi gry w ./game
set -e
cd "$(dirname "$0")"

APP_NAME="Fallout Community Edition.app"
APP="game/$APP_NAME"

# Jeśli aplikacji nie ma w katalogu gry, zbuduj ją i skopiuj.
if [ ! -d "$APP" ]; then
    echo "Brak $APP - buduję..."
    # Flagi ochronne: kod silnika pochodzi z dekompilacji i miejscami polega na
    # zachowaniu, które nowe kompilatory traktują jako niezdefiniowane.
    cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
        "-DCMAKE_CXX_FLAGS=-ftrivial-auto-var-init=zero -fno-strict-aliasing -fwrapv -fno-delete-null-pointer-checks"
    cmake --build build
    cp -R "build/$APP_NAME" game/
fi

open "$APP"
