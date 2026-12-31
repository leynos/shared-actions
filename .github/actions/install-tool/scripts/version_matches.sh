# A bare version occupies the whole first line. Other tools include a
# named version in a longer banner, preserving the existing probe contract.
version_matches() {
  local banner="$1" expected="$2" first
  if [[ "$expected" == *" "* ]]; then
    [[ "$banner" == *"$expected"* ]]
  else
    first="${banner%%$'\n'*}"
    [[ "${first%$'\r'}" == "$expected" ]]
  fi
}
