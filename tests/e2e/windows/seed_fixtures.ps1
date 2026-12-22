# Seeds fake credential/key fixtures for harvest tests. Safe: fake values only.
$ErrorActionPreference = "Stop"
$home_ = $env:USERPROFILE

New-Item -ItemType Directory -Force -Path "$home_\.ssh" | Out-Null
Set-Content -Path "$home_\.ssh\id_rsa" -Encoding ascii -Value @"
-----BEGIN OPENSSH PRIVATE KEY-----
FAKE-TEST-KEY-FOR-HARVEST-ONLY
-----END OPENSSH PRIVATE KEY-----
"@
Set-Content -Path "$home_\.ssh\config" -Encoding ascii -Value "Host test-box`n  HostName 10.0.0.10`n  User tester"

New-Item -ItemType Directory -Force -Path "$home_\.aws" | Out-Null
Set-Content -Path "$home_\.aws\credentials" -Encoding ascii -Value @"
[default]
aws_access_key_id = AKIAFAKETESTKEY0001
aws_secret_access_key = fakeSecretKeyForTestingOnly0000000000000001
"@

New-Item -ItemType Directory -Force -Path "$home_\project" | Out-Null
Set-Content -Path "$home_\project\.env" -Encoding ascii -Value @"
API_TOKEN=test-token-1234567890
DB_PASSWORD=not-a-real-password
"@
Set-Content -Path "$home_\project\notes.txt" -Encoding ascii -Value "harvest smoke test file"

New-Item -ItemType Directory -Force -Path "$home_\Desktop" | Out-Null
Set-Content -Path "$home_\Desktop\secret-notes.txt" -Encoding ascii -Value "fixture file for file_upload test"

Write-Host "Fixtures seeded under $home_"
