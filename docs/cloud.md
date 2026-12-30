# Starting from your cloud

A PC can start a system from your own OneDrive or Google Drive, with no Boot-Anything server near
it: at a friend's house, at work, or anywhere with internet. Your Boot-Anything server puts the
systems into a folder there once, and keeps them up to date. The PC needs only the Boot-Anything
stick and an internet connection.

> [!IMPORTANT]
> This needs Boot-Anything's own registration at Microsoft and at Google. Until the project has
> registered both apps, the website says "Not set up yet" and the PC offers no cloud. See
> [For the project owner](#for-the-project-owner-registering-the-two-apps).

## What goes into the cloud

Only systems that start without any network can start from the cloud, because the PC loads the
whole system before it starts it, as it does for [systems over Wi-Fi](wifi.md#what-it-can-start).
Today these are Ubuntu 26.04 and Ubuntu 24.04, about 1 GB each, which then run from memory: the PC
needs 5 GB of memory or more.

| Cloud | Folder | What Boot-Anything can see there |
|---|---|---|
| OneDrive | `Apps/Boot-Anything` | Only this folder. Microsoft calls it the app folder. |
| Google Drive | `Boot-Anything` in My Drive | Only the files that Boot-Anything itself made. A file that you put there yourself stays invisible to it. |

The folder holds `manifest.json`, the list of systems with the size and SHA-256 checksum of every
file, and the files themselves, whose names end in the start of their checksum, such as
`systems/ubuntu/squashfs-3f2a9c1b7d4e5f60`. Do not change them by hand: the website puts them back
the way they should be.

## Fill the folder from the website

1. On Boot-Anything's website, find **Your cloud** and choose **Sign in to OneDrive** or
   **Sign in to Google Drive**.
2. The website shows a short code and an address. Open the address on any device, sign in to your
   Microsoft or Google account there, type the code, and allow Boot-Anything.
3. Choose the systems to put there, and a password for their Ubuntu. Then choose
   **Put them in my OneDrive** (or Google Drive).

Only systems that the server has downloaded already can be chosen. It uploads them in pieces of
10 MB. It goes on after a lost connection, and after a restart of the server, from where
it stopped; it waits when the service asks it to. Before it starts, it checks that there is room,
and says how much is missing if there is not.

After that, it uploads only what changed: a new version of Ubuntu, or a new password. Files that no
system needs any more are deleted once the new list is in place.

- **Google Drive** deletes them at once.
- **OneDrive** moves them to its recycle bin, which counts toward your storage until it is emptied,
  by you or after 30 days. Deleting for good would need permission for all your files.

### The password

The Ubuntu from the cloud gets its own password, which you choose on the website. The website
refuses the password of the server's Ubuntu, because the cloud's is stored as plain text in the
folder (in the file `seed/user-data-…`). Anyone who can open your OneDrive or Google Drive can read
it, and so can anyone who has the server's `data` folder. The PC does not show it.

### Signing out

**Sign out** forgets the sign-in on the server. The files stay in the cloud, and PCs can still
start from them.

- **Google Drive**: Boot-Anything also ends the sign-in at Google.
- **OneDrive**: Microsoft offers apps no way to end their own sign-in. To cut Boot-Anything off
  completely, remove it at [account.live.com/consent/Manage](https://account.live.com/consent/Manage)
  for a personal account, or at [myapps.microsoft.com](https://myapps.microsoft.com) for a work or
  school account.

## Start a PC from it

1. Start the PC from the Boot-Anything stick (see [Make one](stick.md#make-one)).
2. In its home menu, choose **Start from your cloud**. It joins the network by cable, or asks for
   the Wi-Fi network.
3. Choose OneDrive or Google Drive. The PC shows a code, the address to type it at, and a QR code
   of that address for a phone.
4. On your phone or another computer, open the address, sign in, type the code, and allow
   Boot-Anything. The PC sees that by itself.
5. The PC shows your account and the systems in your folder. Choose one. The PC loads it, checking
   every piece of 32 MB as it arrives, and starts it.

To start from the cloud every time, put `start = cloud` into the stick's
`boot-anything-linux.txt`. Nothing about your cloud is stored on the stick.

## What checks what

| Who | Protects against |
|---|---|
| HTTPS, with certificates checked against Alpine's list on the PC | Someone on the network between the PC and Microsoft or Google |
| SHA-256 of every piece, from the manifest | A damaged download, and a file that someone changed without changing the manifest |
| Microsoft's and Google's sign-in | Anyone without your account |

The checksums come from the same folder as the files. **Anyone who can write to the folder can
change a system and its checksums together, and the PC starts it.** Today that is:

- you, and anyone with your Microsoft or Google password;
- your Boot-Anything server, and anyone who has its `data` folder;
- for OneDrive, other copies of Boot-Anything that you signed in to the same account; for Google
  Drive, any app of Boot-Anything's Google project that you allowed.

Other apps that you allowed full access to your files, such as sync programs, can also change it.

Proposed remedy, not built yet: the server signs `manifest.json` with a key of its own, in
`data/`, and the person copies the public half onto the stick next to the `.efi` file. The PC then
starts only systems whose manifest that key signed, and says so when the key is missing. The
small Linux has the OpenSSL library already, so checking an Ed25519 signature needs a few lines of C
next to bdmenu, or the `openssl` program. Python's standard library cannot make Ed25519
signatures, so the server would need the `cryptography` package or an HMAC with a secret shared
through the stick instead.

### The code on the screen

The code works for 15 minutes at Microsoft and 30 at Google, for anyone who types it first. Somebody who photographs it
and types it with their own account makes the PC load from *their* cloud: the PC then shows their
account name at the bottom left before it lists anything, so check that it is yours. The reverse is
the risk that matters more: never type a code that someone else shows or sends you, because that
gives their PC access to your Boot-Anything folder.

### A lost stick

The stick holds no sign-in, token or cloud password: the PC keeps its sign-in in memory only, and
forgets it when the next system starts or the PC turns off. The stick may hold your Wi-Fi password
(see [Settings](stick.md#settings)). Someone could change the `.efi` file
on it to catch your next sign-in; with Secure Boot on and your own key enrolled, a changed file does
not start (see [Secure Boot](secure-boot.md#your-own-key)).

### Tokens

- The server keeps its sign-in in `data/cloud-token.json`, and the upload addresses (which work
  like passwords for one file) and the cloud password in `data/cloud.json`. Only the owner of these
  files can read them.
- They give access to the Boot-Anything folder only, not to your other files.
- Neither the server nor the PC writes tokens, codes or upload addresses into a log. The PC gives
  them to `curl` on its standard input, so they do not show in the list of running programs.

### A wrong clock

Certificates cannot be checked while a PC's clock is far off, as it is when its battery is empty.
The PC sets its clock from the internet (NTP) in the background and waits for it when a certificate
looks wrong. NTP is not protected: someone on the local network could set the clock back, but they
would still need the private key of a certificate that Microsoft or Google once used.

## Status

Tried against `tests/cloud_stand_in.py`, a local server that answers like both services (see
below), with a system of 777 MB: signing in on the website, uploading, a server restart halfway
through the largest file, then the PC's script signing in, listing, downloading and checking the
same system. Not tried against the real OneDrive and Google Drive, because the apps are not
registered yet, and not yet on a real PC.

## For the project owner: registering the two apps

Both services need Boot-Anything registered once, by whoever publishes Boot-Anything. The
results go into [`bootanything/cloud_apps.json`](../bootanything/cloud_apps.json), which
`linux/build.py` copies into the small Linux as `/etc/boot-anything/cloud_apps.json`. Until then all
IDs there are empty. Checked against the documentation on 30 December 2026.

### Microsoft (OneDrive)

What it asks for:

- **A Microsoft Entra tenant.** A personal Microsoft account alone has none. Microsoft's
  [quickstart](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-create-new-tenant)
  sends you to create an Azure account, whose sign-up asks for a phone number and a credit or debit
  card "for identity verification"; it charges nothing, but may hold one dollar
  ([Azure account FAQ](https://azure.microsoft.com/en-us/pricing/purchase-options/azure-account)).
  A tenant that you already have through Microsoft 365 for business or Azure works as well.
- **No payment** for the registration itself.
- **Publisher verification is optional.** It needs a verified
  [Microsoft AI Cloud Partner Program](https://learn.microsoft.com/en-us/entra/identity-platform/publisher-verification-overview)
  account. Without it, Microsoft marks the app "unverified"; personal accounts can still allow it,
  but in organizations with risk-based consent, people cannot allow an unverified app themselves.

Steps, in the [Microsoft Entra admin center](https://entra.microsoft.com)
([Microsoft's guide](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app)):

1. **Entra ID** > **App registrations** > **New registration**.
2. Name: `Boot-Anything`. OneDrive names the app folder after it, so users find `Apps/Boot-Anything`.
3. Supported account types: **Accounts in any organizational directory and personal Microsoft
   accounts**. No redirect address.
4. **Register**, and copy the **Application (client) ID**.
5. **Authentication** > **Advanced settings** > **Allow public client flows**: **Yes**, then
   **Save**. The sign-in with a code needs it
   ([public client](https://learn.microsoft.com/en-us/entra/identity-platform/scenario-desktop-app-registration)).
6. **API permissions** > **Add a permission** > **Microsoft Graph** > **Delegated permissions**:
   `Files.ReadWrite.AppFolder` and `offline_access`. Remove `User.Read`, which Boot-Anything does
   not use. No administrator consent is needed.
7. Put the ID into `cloud_apps.json` as `onedrive.client_id`. There is no secret.

`Files.ReadWrite.AppFolder` reaches only the app folder
([app folder](https://learn.microsoft.com/en-us/onedrive/developer/rest-api/concepts/special-folders-appfolder)).
The PC uses it too: Microsoft has no read-only permission for the app folder, and `Files.Read`
would let it read all of a person's files. The website and the PC must use the same ID, because
each ID has its own app folder.

### Google (Google Drive)

What it asks for:

- **A Google account and a Google Cloud project.** No billing account: "All standard use of the
  Google Drive API is available at no additional cost"
  ([limits](https://developers.google.com/workspace/drive/api/guides/limits)). Google says that
  charges for using more than its limits are planned for later in 2026; the limit per project is
  1 TB downloaded per day, which all users of Boot-Anything's project share, about 1,000 PC starts.
- **No app verification** for `drive.file`, which is a non-sensitive scope. To show the app's name
  and logo on Google's consent page, Google asks for brand verification, which needs a home page
  and a privacy policy on a domain that you have verified
  ([OAuth app verification](https://support.google.com/cloud/answer/13463073)).
- **Publishing it.** While the app is in "Testing", only listed test users can sign in, and their
  sign-ins end after 7 days
  ([refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)).

Steps, in the [Google Cloud console](https://console.cloud.google.com)
([Google's guide](https://developers.google.com/identity/protocols/oauth2/limited-input-device)):

1. Create a project called `Boot-Anything`.
2. **APIs & Services** > **Library** > **Google Drive API** > **Enable**.
3. **Google Auth platform** > **Branding**: app name `Boot-Anything`, a support address, and a
   developer contact address.
4. **Audience**: user type **External**, then **Publish app**, so that it is "In production".
5. **Data Access** > **Add or Remove Scopes**: only
   `https://www.googleapis.com/auth/drive.file`. Google does not allow wider Drive scopes for
   sign-in with a code, and does not need them.
6. **Clients** > **Create Client** > **TVs and Limited Input devices**, named `Boot-Anything website`.
   Copy the client ID and the client secret; the console shows the whole secret only now
   ([Manage OAuth clients](https://support.google.com/cloud/answer/15549257)).
7. Create a second client the same way, named `Boot-Anything PC`.
8. Put them into `cloud_apps.json`: the first as `google.client_id` and `google.client_secret`, the
   second as `google.pc_client_id` and `google.pc_client_secret`.

Why two clients: Google keeps at most 100 sign-ins per account and client, and drops the oldest
without warning ([limits](https://developers.google.com/identity/protocols/oauth2#expiration)).
With one client, every PC start would add one, and after 100 starts the website would be signed
out. Both clients belong to the same project, so the PC sees the files that the website made.

About the client secrets: Google's sign-in with a code requires them, and Google says that for
apps that run on people's devices "the client secret is obviously not treated as a secret"
([installed applications](https://developers.google.com/identity/protocols/oauth2#installed)).
They will be readable in the released files either way. GitHub's push protection recognizes
Google client secrets ([supported patterns](https://docs.github.com/en/code-security/reference/secret-security/supported-secret-scanning-patterns))
and stops a push that contains them. Either allow that push for `cloud_apps.json`, or keep the
secrets out of git and have the release workflow write them into `cloud_apps.json` from repository
secrets.

## Build and test

| Path | What it does |
|---|---|
| [`bootanything/cloud.py`](../bootanything/cloud.py) | Sign-in, tokens, the manifest, uploads that go on after errors and restarts |
| [`bootanything/web/cloud.js`](../bootanything/web/cloud.js) | The card "Your cloud" on the website |
| [`linux/rootfs/bin/boot-anything-cloud`](../linux/rootfs/bin/boot-anything-cloud) | The PC's side: sign-in, list, download with checks, start |
| [`tests/cloud_stand_in.py`](../tests/cloud_stand_in.py) | A local server that answers like Microsoft's and Google's services |
| [`tests/test_cloud.py`](../tests/test_cloud.py) | Tests of both sides against it |

The stand-in also lets you try the whole thing at home:

```bash
tests/cloud_stand_in.py --apps /tmp/cloud_apps.json &
BOOT_ANYTHING_CLOUD_APPS=/tmp/cloud_apps.json python3 -m bootanything
# The website now offers both clouds. Approve a code with:
curl -d user_code=ABCD-1234 -d answer=allow http://127.0.0.1:8765/approve
```

It behaves like the real services in what Boot-Anything uses: sign-in that waits, is told to slow
down, is declined or expires; tokens that expire; OneDrive's upload sessions in multiples of
320 KiB and Google's resumable uploads in multiples of 256 KiB; and, on request, answers 429 with
`Retry-After`, Google's 403 for too many requests, connections that break halfway through a piece,
upload sessions that expire, and a full account.
