# Security policy

## Supported versions

Security fixes go into the latest release. Please update before reporting.

## Reporting a vulnerability

Report it privately through [GitHub security advisories](https://github.com/gouldjames/ha-powerwall-tedapi/security/advisories/new). Please don't open a public issue.

Include what is affected, how to reproduce it, and the integration and Home Assistant versions. You'll get a reply as soon as possible.

## Keep your secrets out of reports

Never post these in an issue, pull request, log or screenshot:

- the private key (`tedapi_rsa_private.pem`),
- the Tesla refresh or access token (`.pypowerwall.auth`),
- the gateway password (from the QR sticker).

The integration's diagnostics hide the password, email, site ID, serial numbers (packs are numbered instead), MAC addresses and the tariff's plan and retailer names. The optional gateway configuration also leaves out the location (the country, grid code and time zone stay), names, the network area (distributor, utility, retailer) and credentials. Check a download before you share it. If a secret has been exposed, register a new key (**Configure → Register a new signed key**: it makes another key and removes the exposed key's file once the Powerwall has confirmed the new one) and sign in to Tesla again. The Powerwall itself keeps trusting a key it has confirmed, and this integration can't take one off the Powerwall. Signed access also needs the gateway password and a connection to the gateway on your network.

## How the integration stores secrets

- **Signed key:** the RSA private key is stored as a file in your Home Assistant configuration folder (`tesla_tedapi/` by default, readable by the owner only). Anyone with this file and access to your network can control the Powerwall.
- **Tesla sign-in:** the Owner API token cache is stored in the same folder. Tesla Fleet and Teslemetry keep their own sign-in in their integrations.
- **Gateway password:** stored in the config entry.

All of these are included in Home Assistant backups. Keep your backups private.

## Verifying a download

Each release from 2.10.1 on carries `tesla_tedapi.zip`, which HACS installs, and `tesla_tedapi.zip.sha256`. Both are built by this repository's Release workflow from the tagged commit, which also records a signed attestation of where the zip was built. The examples use 2.10.1: for another release, change every 2.10.1 in them.

1. Download both files from the release into an empty folder. They are release files, not part of a clone, so `git pull` doesn't fetch them. Use the release page, or the [GitHub CLI](https://cli.github.com/):

   ```bash
   gh release download v2.10.1 --repo gouldjames/ha-powerwall-tedapi --pattern 'tesla_tedapi.zip*' --dir tedapi-v2.10.1
   cd tedapi-v2.10.1
   ```

2. Check the checksum. It should print `tesla_tedapi.zip: OK`:

   ```bash
   sha256sum -c tesla_tedapi.zip.sha256          # Linux
   shasum -a 256 -c tesla_tedapi.zip.sha256      # macOS
   ```

3. Check the attestation. It should pass and name `.github/workflows/release.yml@refs/tags/v2.10.1`:

   ```bash
   gh attestation verify tesla_tedapi.zip --repo gouldjames/ha-powerwall-tedapi \
     --signer-workflow gouldjames/ha-powerwall-tedapi/.github/workflows/release.yml \
     --source-ref refs/tags/v2.10.1
   ```
