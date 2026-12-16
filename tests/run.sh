#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker build -q -t support-bot-review:local .
SUITE_DIR=$(mktemp -d)
export SUITE_DIR
mkdir "$SUITE_DIR/handlers" "$SUITE_DIR/tests"
cp ./*.py "$SUITE_DIR/"
cp handlers/*.py "$SUITE_DIR/handlers/"
cp tests/test_*.py "$SUITE_DIR/tests/"
test_compose() {
    docker compose --env-file /dev/null -p "support-tests-$$" -f tests/compose.yml "$@"
}
cleanup() {
    test_compose down
    rm -r "$SUITE_DIR"
}
trap cleanup EXIT
test_compose up --exit-code-from tests --attach tests
