import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest
import zipfile

import yaml


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / ".pipelines" / "helpers" / "terraform" / "terraform-installer.yaml"
VERSION = "1.17.2"


class TerraformInstallerTests(unittest.TestCase):
    def run_installer(self, version=VERSION, path_version="", cache_version="",
                      empty_cache=False, metadata_failures=0, download_failures=0,
                      checksum="valid", downloaded_version=VERSION, cache_exit=0,
                      releases=None):
        with tempfile.TemporaryDirectory(prefix="terraform-installer-") as directory:
            base = Path(directory)
            tools = base / "agent tools"
            cached = tools / f"terraform_{VERSION}"
            tool_name = "terraform.exe" if os.name == "nt" else "terraform"
            if cache_version or empty_cache:
                cached.mkdir(parents=True)
            if cache_version:
                (cached / tool_name).write_text("cached fixture", encoding="utf-8")
            archive = base / "fixture.zip"
            with zipfile.ZipFile(archive, "w") as fixture:
                fixture.writestr(tool_name, "downloaded fixture")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            operating_system = {"Windows": "windows", "Linux": "linux",
                                "Darwin": "darwin"}[platform.system()]
            architecture = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64",
                            "aarch64": "arm64", "x86": "386", "i386": "386"}[
                                platform.machine().lower()]
            archive_name = f"terraform_{VERSION}_{operating_system}_{architecture}.zip"
            sums = f"{digest}  {archive_name}\n"
            if checksum == "mismatch":
                sums = f"{'0' * 64}  {archive_name}\n"
            elif checksum == "missing":
                sums = f"{digest}  terraform_{VERSION}_other.zip\n"
            env = {
                **os.environ, "TF_VERSION": version, "TOOLS_PATH": str(tools),
                "FIXTURE": str(archive), "EVENTS": str(base / "events.jsonl"),
                "STATE": str(base / "state.json"), "SUMS": sums,
                "PATH_VERSION": path_version, "CACHE_VERSION": cache_version,
                "CACHE_EXIT": str(cache_exit), "DOWNLOADED_VERSION": downloaded_version,
                "METADATA_FAILURES": str(metadata_failures),
                "DOWNLOAD_FAILURES": str(download_failures),
                "RELEASES": json.dumps(releases if releases is not None else [
                    {"version": "9.0.0-beta1", "is_prerelease": True},
                    {"version": VERSION, "is_prerelease": False},
                ]),
            }
            # Mock only external discovery, HTTP, waits and executable invocation.
            # Archive extraction and SHA256 hashing execute the real PowerShell cmdlets.
            harness = r"""
$ErrorActionPreference = 'Stop'
$script:MetadataAttempts = 0
$script:DownloadAttempts = 0
$script:CachedVersion = $env:CACHE_VERSION
$script:CacheExit = [int]$env:CACHE_EXIT
function Record-Event($Event) {
  ConvertTo-Json -InputObject $Event -Compress | Add-Content $env:EVENTS
}
function Fake-PathTerraform {
  Record-Event @{ kind = 'path-version'; arguments = @($args) }
  $global:LASTEXITCODE = 0
  @{ terraform_version = $env:PATH_VERSION } | ConvertTo-Json -Compress
}
function Fake-CachedTerraform {
  Record-Event @{ kind = 'cache-version'; arguments = @($args) }
  $global:LASTEXITCODE = $script:CacheExit
  if ($script:CachedVersion -eq 'invalid-json') { 'invalid-json'; return }
  @{ terraform_version = $script:CachedVersion } | ConvertTo-Json -Compress
}
$toolName = if ($IsWindows) { 'terraform.exe' } else { 'terraform' }
$cachePath = Join-Path (Join-Path $env:TOOLS_PATH 'terraform_1.17.2') $toolName
$pathTool = Join-Path (Split-Path $env:FIXTURE) $toolName
Set-Alias -Name $pathTool -Value Fake-PathTerraform
Set-Alias -Name $cachePath -Value Fake-CachedTerraform
function Get-Command {
  param($Name, $CommandType, $ErrorAction)
  if ($Name -ne 'terraform') { throw "Unexpected command discovery: $Name" }
  if ($env:PATH_VERSION) { [pscustomobject]@{ Path = $pathTool } }
}
function Start-Sleep {
  param($Seconds)
  Record-Event @{ kind = 'sleep'; seconds = $Seconds }
}
function Invoke-WebRequest {
  param($Uri, $OutFile, $TimeoutSec, $ErrorAction)
  Record-Event @{ kind = 'http'; uri = $Uri; timeout = $TimeoutSec; out = $OutFile }
  if ($Uri -like 'https://api.releases.hashicorp.com/*') {
    $script:MetadataAttempts++
    if ($script:MetadataAttempts -le [int]$env:METADATA_FAILURES) {
      throw 'Received an unexpected EOF or 0 bytes from the transport stream.'
    }
    return [pscustomobject]@{ Content = $env:RELEASES; StatusCode = 200 }
  }
  if ($Uri -like '*_SHA256SUMS') {
    return [pscustomobject]@{ Content = $env:SUMS; StatusCode = 200 }
  }
  if ($Uri -like '*.zip') {
    $script:DownloadAttempts++
    if ($script:DownloadAttempts -le [int]$env:DOWNLOAD_FAILURES) {
      Set-Content -Path $OutFile -Value 'partial download'
      throw 'Received an unexpected EOF or 0 bytes from the transport stream.'
    }
    Copy-Item $env:FIXTURE $OutFile -Force
    return
  }
  throw "Unexpected HTTP request: $Uri"
}
function Expand-Archive {
  param($Path, $DestinationPath, [switch]$Force)
  Record-Event @{ kind = 'extract' }
  Microsoft.PowerShell.Archive\Expand-Archive @PSBoundParameters
  $script:CachedVersion = $env:DOWNLOADED_VERSION
  $script:CacheExit = 0
}
$originalPath = $env:PATH
& {
""" + yaml.safe_load(INSTALLER.read_text(encoding="utf-8"))["steps"][0]["pwsh"] + r"""
}
@{ path = $env:PATH; originalPath = $originalPath } |
  ConvertTo-Json -Compress | Set-Content $env:STATE
"""
            script = base / "test.ps1"
            script.write_text(harness, encoding="utf-8")
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(script)],
                env=env, capture_output=True, text=True, timeout=30,
            )
            events_path = base / "events.jsonl"
            events = [json.loads(line) for line in
                      events_path.read_text(encoding="utf-8-sig").splitlines()
                      ] if events_path.exists() else []
            state_path = base / "state.json"
            state = json.loads(state_path.read_text(encoding="utf-8-sig")
                               ) if state_path.exists() else None
            return result, events, state, str(cached), Path(f"{cached}.zip").exists()

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def http_events(self, events):
        return [event for event in events if event["kind"] == "http"]

    def test_exact_path_works_with_metadata_api_unavailable(self):
        result, events, state, _, _ = self.run_installer(
            path_version=VERSION, metadata_failures=99)
        self.assert_success(result)
        self.assertEqual(self.http_events(events), [])
        self.assertEqual(state["path"], state["originalPath"])
        self.assertEqual(events[0]["arguments"], ["version", "-json"])

    def test_exact_cache_works_with_metadata_api_unavailable(self):
        result, events, state, cached, _ = self.run_installer(
            path_version="1.16.0", cache_version=VERSION, metadata_failures=99)
        self.assert_success(result)
        self.assertEqual(self.http_events(events), [])
        self.assertEqual(state["path"], cached + os.pathsep + state["originalPath"])
        self.assertIn("##vso[task.setvariable variable=PATH]", result.stdout)
        self.assertEqual([event["kind"] for event in events],
                         ["path-version", "cache-version"])

    def test_exact_fresh_download_uses_official_urls_without_metadata(self):
        result, events, state, cached, zip_exists = self.run_installer(metadata_failures=99)
        self.assert_success(result)
        requests = self.http_events(events)
        prefix = f"https://releases.hashicorp.com/terraform/{VERSION}/terraform_{VERSION}"
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["uri"], prefix + "_SHA256SUMS")
        self.assertTrue(requests[1]["uri"].startswith(prefix + "_"))
        self.assertTrue(requests[1]["uri"].endswith(".zip"))
        self.assertTrue(all(event["timeout"] == 60 for event in requests))
        self.assertEqual(events[-1]["kind"], "cache-version")
        self.assertEqual(state["path"], cached + os.pathsep + state["originalPath"])
        self.assertFalse(zip_exists)

    def test_invalid_cached_binaries_are_not_reused(self):
        for case in ({"empty_cache": True}, {"cache_version": "1.16.0"},
                     {"cache_version": "invalid-json"},
                     {"cache_version": VERSION, "cache_exit": 7}):
            with self.subTest(case=case):
                result, events, _, _, _ = self.run_installer(**case)
                self.assert_success(result)
                self.assertEqual(len(self.http_events(events)), 2)
                self.assertIn("extract", [event["kind"] for event in events])

    def test_checksum_failures_prevent_extraction_and_path_publication(self):
        for checksum in ("missing", "mismatch"):
            with self.subTest(checksum=checksum):
                result, events, state, _, zip_exists = self.run_installer(checksum=checksum)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("extract", [event["kind"] for event in events])
                self.assertNotIn("##vso[task.setvariable", result.stdout)
                self.assertIsNone(state)
                self.assertFalse(zip_exists)
                self.assertIn("checksum", result.stderr.lower())

    def test_downloaded_version_must_match(self):
        result, events, _, _, zip_exists = self.run_installer(downloaded_version="1.16.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("extract", [event["kind"] for event in events])
        self.assertNotIn("##vso[task.setvariable", result.stdout)
        self.assertIn("did not report required version", result.stderr)
        self.assertFalse(zip_exists)

    def test_latest_retries_then_resolves_stable_release_before_reuse(self):
        result, events, _, _, _ = self.run_installer(
            version="latest", path_version=VERSION, metadata_failures=2)
        self.assert_success(result)
        requests = self.http_events(events)
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(event["uri"] ==
                            "https://api.releases.hashicorp.com/v1/releases/terraform?limit=20"
                            and event["timeout"] == 60 for event in requests))
        self.assertEqual([event["seconds"] for event in events if event["kind"] == "sleep"],
                         [2, 2])
        self.assertEqual(events[-1]["kind"], "path-version")

    def test_latest_metadata_retry_exhaustion_does_not_fall_back(self):
        result, events, _, _, _ = self.run_installer(
            version="latest", path_version=VERSION, cache_version=VERSION,
            metadata_failures=99)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.http_events(events)), 3)
        self.assertEqual({event["kind"] for event in events}, {"http", "sleep"})
        self.assertIn("failed after 3 attempts", result.stderr)
        self.assertIn("unexpected EOF", result.stderr)
        self.assertNotIn("##vso[task.setvariable", result.stdout)

    def test_archive_transport_retries_and_exhaustion(self):
        for failures in (1, 99):
            with self.subTest(failures=failures):
                result, events, _, _, zip_exists = self.run_installer(
                    download_failures=failures)
                requests = self.http_events(events)
                self.assertEqual(len(requests), 1 + min(failures + 1, 3))
                self.assertTrue(all(event["timeout"] == 60 for event in requests))
                self.assertFalse(zip_exists)
                if failures == 1:
                    self.assert_success(result)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("extract", [event["kind"] for event in events])
                    self.assertIn("failed after 3 attempts", result.stderr)

    def test_latest_empty_metadata_fails_explicitly(self):
        result, events, _, _, _ = self.run_installer(version="latest", releases=[])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.http_events(events)), 1)
        self.assertIn("did not contain a stable release", result.stderr)

    def test_invalid_version_fails_without_network(self):
        result, events, _, _, _ = self.run_installer(version="../invalid")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, [])
        self.assertIn("Expected an exact Terraform version", result.stderr)


if __name__ == "__main__":
    unittest.main()
