#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d "${IVYEA_OUT:-${TMPDIR:-/tmp}}/ivyea-android-test.XXXXXXXX")
javac -encoding UTF-8 --release 8 -d "$work" \
    src/com/ivyea/ops/mobile/Endpoint.java tests/EndpointTest.java \
    src/com/ivyea/ops/mobile/FeedPolicy.java tests/FeedPolicyTest.java \
    src/com/ivyea/ops/mobile/WorkspaceLinks.java tests/WorkspaceLinksTest.java
java -cp "$work" com.ivyea.ops.mobile.EndpointTest
java -cp "$work" com.ivyea.ops.mobile.FeedPolicyTest
java -cp "$work" com.ivyea.ops.mobile.WorkspaceLinksTest
