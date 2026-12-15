# Check that Pokebot's Windows files are signed by the owner's certificate and unchanged since.
# Read-only. Works on the installer or on an installed app:
#
#   powershell -ExecutionPolicy Bypass -File verify-signature.ps1 -Path .\PokebotSetup.exe
#   powershell -ExecutionPolicy Bypass -File verify-signature.ps1 -Path $env:LOCALAPPDATA\Pokebot
#
# The certificate is self-signed, so Windows doesn't trust it on its own ("not trusted root"):
# that's expected. What this checks is that each file's signature still matches its contents
# (any change to a signed file breaks it) and that the signer is the owner's certificate.
param(
  [Parameter(Mandatory = $true)][string]$Path,
  # SHA-1 thumbprint of the owner's public certificate (desktop/signing/pokebot-self-signed.cer).
  [string]$Thumbprint = "4BFEDAC5300E227062DCE63002E600B85CCB10EB"
)

$files = if (Test-Path $Path -PathType Container) {
  Get-ChildItem $Path -Recurse -File -Include *.exe, *.dll
} else {
  Get-Item $Path
}

$counts = @{ ok = 0; trusted = 0; tampered = 0; foreign = 0; unsigned = 0 }
foreach ($file in $files) {
  $sig = Get-AuthenticodeSignature -FilePath $file.FullName
  $name = $file.FullName.Substring([Math]::Max(0, $file.FullName.Length - 90))
  if ($sig.Status -eq "HashMismatch") {
    Write-Host "TAMPERED  $name" -ForegroundColor Red; $counts.tampered++
  } elseif ($sig.Status -eq "NotSigned" -or -not $sig.SignerCertificate) {
    Write-Host "unsigned  $name" -ForegroundColor Yellow; $counts.unsigned++
  } elseif ($sig.SignerCertificate.Thumbprint -ne $Thumbprint -and $sig.Status -eq "Valid") {
    # Already signed by a publisher Windows trusts (Microsoft's C++ runtime DLLs): kept as is.
    $counts.trusted++
  } elseif ($sig.SignerCertificate.Thumbprint -ne $Thumbprint) {
    Write-Host "FOREIGN   $name (signed by $($sig.SignerCertificate.Subject))" -ForegroundColor Red; $counts.foreign++
  } else {
    $counts.ok++
  }
}

Write-Host ""
Write-Host ("Signed by you and unchanged: {0}   Signed by a trusted publisher: {1}   Unsigned: {2}   Signed by someone else: {3}   TAMPERED: {4}" -f `
  $counts.ok, $counts.trusted, $counts.unsigned, $counts.foreign, $counts.tampered)
if ($counts.tampered -or $counts.foreign) { Write-Host "FAIL: a file was changed after signing, or re-signed by someone else." -ForegroundColor Red; exit 1 }
if ($counts.ok -eq 0) { Write-Host "FAIL: nothing here is signed with your certificate." -ForegroundColor Red; exit 1 }
Write-Host "PASS"
