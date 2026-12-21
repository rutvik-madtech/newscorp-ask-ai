#!/bin/bash
# Installs the DevOps tools into one folder: boto3 and the CodeCommit git helper, Terraform (checked against HashiCorp's SHA256SUMS) and Checkov
set -euo pipefail
dir="${1:-$HOME/.newscorp-devops/tools}"
tf_version="${TF_VERSION:-1.17.1}"
checkov_version="${CHECKOV_VERSION:-3.4.3}"
mkdir -p "$dir/bin"

[ -x "$dir/venv/bin/python" ] || python3 -m venv "$dir/venv"
"$dir/venv/bin/pip" install --quiet --disable-pip-version-check boto3==1.45.5 git-remote-codecommit==1.18 pyyaml==6.0.5

if ! "$dir/bin/terraform" version 2>/dev/null | grep -q "v$tf_version"; then
  tmp="$(mktemp -d)"
  base="https://releases.hashicorp.com/terraform/$tf_version"
  zip="terraform_${tf_version}_linux_amd64.zip"
  curl -sSfL -o "$tmp/$zip" "$base/$zip"
  curl -sSfL -o "$tmp/SHA256SUMS" "$base/terraform_${tf_version}_SHA256SUMS"
  (cd "$tmp" && grep " $zip\$" SHA256SUMS | sha256sum -c - >/dev/null)
  "$dir/venv/bin/python" -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extract('terraform', sys.argv[2])" "$tmp/$zip" "$dir/bin"
  chmod +x "$dir/bin/terraform"
  rm -rf "$tmp"
fi

if ! "$dir/bin/checkov" --version 2>/dev/null | grep -qx "$checkov_version"; then
  [ -x "$dir/checkov/bin/python" ] || python3 -m venv "$dir/checkov"
  "$dir/checkov/bin/pip" install --quiet --disable-pip-version-check "checkov==$checkov_version"
  ln -sf "$dir/checkov/bin/checkov" "$dir/bin/checkov"
fi

echo "Tools ready in $dir: $("$dir/bin/terraform" version | head -1), Checkov $("$dir/bin/checkov" --version), $("$dir/venv/bin/python" -c 'import boto3; print("boto3", boto3.__version__)')"
