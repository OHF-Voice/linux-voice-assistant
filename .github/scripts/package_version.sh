#!/usr/bin/env bash
# Prints the version of the linux-voice-assistant package for a Docker build. It is derived from the Git tags with
# setuptools-scm, the same way a local installation derives it (see [tool.setuptools_scm] in pyproject.toml): on a tag
# v2.1.1 it is 2.1.1, on a later commit for example 2.1.2.dev3+gabc1234. The Docker build context has no .git, so the
# build workflows pass this version as the build argument VERSION (see Dockerfile).
#
# Usage: .github/scripts/package_version.sh [label]
#   label: optional, appended to the local part of the version, for example pr319 gives 2.1.2.dev3+gabc1234.pr319.
# Needs the Git history with tags (actions/checkout with fetch-depth: 0) and pipx. Run it in the root of the checkout.
set -euo pipefail

SETUPTOOLS_SCM_VERSION="10.3.4"

version="$(pipx run --spec "setuptools-scm==${SETUPTOOLS_SCM_VERSION}" setuptools-scm)"
label="${1:-}"

if [ -n "$label" ]; then
    if [[ "$version" == *+* ]]; then
        version="${version}.${label}"
    else
        version="${version}+${label}"
    fi
fi

echo "$version"
