# HIGHHX integration verification

This is a development increment. HIGHHX_REQUIREMENTS.csv tracks requested functionality and comparisons. Open includes existing functionality awaiting mapping and testing. Partial denotes related code, with only the narrow checks below exercised. No row establishes product parity.

## Setup and use

Use a Python 3.10+ virtual environment and a disposable NOTES_DIR for evaluation. From the repository root run

```sh
python3 -m pip install 'pycrdt>=0.12,<1' 'Pillow>=11.3' playwright
python3 app.py --browser
```

Open Collaboration and create a room or choose Start meeting in Projects to create a new room named after that project. Select Join audio call or Join video call to grant device access. Use Manage room access to invite a participant. Every room member including viewers can join calls and read history. Viewers cannot post. A workspace invitation extends access across its documents. Display names are self-selected. Avoid sensitive material.

The owner can save individual messages into Inbox or use Create task and enter a project number and assignee. Conversion copies text. Subsequent edits, deletion or access revocation do not retract copies. The same message maps to one live task per project. Project JSON export does not preserve deduplication links. The project shortcut preselects the destination for that session only.

Edit an existing project task, attach a static image and choose Compress copy. The original remains attached. The additional WebP is saved only if smaller. For recursive batch processing use

```sh
python3 -m highhxapp.media ./originals ./exports --size 1600 --quality 85 --target 250000
```

Use a separate empty destination. Existing output files are refused. Target is a best effort upper bound in bytes and an unreachable target reports failure. Lossless applies to encoding after orientation, resize and 8-bit pixel conversion. Profiles and metadata are discarded. Codec support depends on Pillow. No animation, HEIC, video or audio processing was added. Compression runs synchronously inside a project transaction. Interrupted writes can leave orphan files.

## Operations and API

Set HIGHHX_COLLAB_URL to an HTTPS origin, HIGHHX_COLLAB_BIND to host:port, and HIGHHX_COLLAB_CERT and HIGHHX_COLLAB_KEY to certificate chain and private key paths. Expose only the dedicated TLS listener to invited peers. Keep the owner service on loopback. No external service was provisioned.

POST JSON to /api/collaboration using the existing owner session or to /room with same origin, X-HIGHHX-Room set to 1 and a room bearer token. Include room and action. Send uses action send with body, unique nonce and optional parent ID. History takes optional query and exclusive before ID, returning up to 50 rows ascending. edit_message, delete_message and pin take id and revision. Editing adds body. Owner-only to_task adds project and optional assignee. call_join, call_poll and call_leave take peer. Signal uses action signal with peer, target, kind and serialized value. The owner /api/projects action compress_attachment takes project, task id in id, name and optional integer quality from 1 to 100.

Before upgrade, stop all clients and the service and copy the entire notes root including hidden databases, journals and _assets to restricted encrypted storage. Collaboration migration 4 adds messages and uses LocalDatabase pre-migration backups. The project link table is additive on first conversion. To roll back, stop the service, preserve the failed root separately, restore the full matching snapshot and prior application version, then check notes, tasks and room history. Restore has not been rehearsed. Browser local storage is outside this backup.

Messages are plaintext in SQLite. Unsent messages persist in browser local storage until delivery, including across session closure. Retry requires reopening the same room and identity. No guaranteed cross-tab queue reconciliation, retention enforcement, secure erasure or end-to-end encrypted messaging. Browser data, backups and plugins require trust. Existing OS credential adapters do not constitute a separately isolated password manager. Vault implementation and independent review remain outstanding.

Calls use direct WebRTC mesh, transient signaling, a 15-second peer lease and a four-device admission cap. Network addresses can be visible to peers. No external ICE servers, SFU, regional failover or guaranteed NAT traversal. Signal loss can require rejoining. Revocation stops signaling and relies on cooperating clients to close direct connections. Strict end-to-end media encryption would preclude ordinary server recording and transcription without a trusted decrypting endpoint. Neither feature was implemented.

## Evidence and gaps

On macOS with Python 3.14, Pillow and optional pycrdt installed, unittest discovery ran 102 tests with 85 passing and 17 skipped. A separate Chrome run passed all four room tests including the opt-in test skipped during discovery.

```sh
python3 -m unittest discover -s tests
HIGHHX_ROOM_BROWSER=1 python3 -m unittest discover -s tests -p test_room_services.py
```

Room tests cover migration from v3, preserving a workspace, duplicate and conflicting sends, reply association, edit, pin, delete, viewer denial, room isolation, owner-only assigned task creation and retry, peer ownership and revocation. Two isolated headless Chrome sessions using synthetic devices exchanged video and delivered a text message through Playwright routing to the real store. This bypassed TLS and sockets for signaling. Media tests cover task attachment membership, BMP to smaller readable WebP, source preservation, resize and target failure.

Desktop owner UI paths, message-to-note conversion, offline recovery, real devices, internet calls, native packaging, accessibility, other platforms, competitive benchmarks and meeting performance under load remain unverified. No commercial readiness or security certification is claimed.

## Current development checkpoint

The earlier migration 4 and feature notes above describe the historical baseline. Back up the entire stopped notes root before opening this version. The room database migrates through version 22. The project database keeps user_version 3 with additive tables. Preserve the previous binary and matching full backup for rollback. Back up the separate private Vault directory independently. Old backups can contain working bearer tokens, stale revision pins and previous secrets. Revoke affected memberships after a rollback.

Install the optional dependencies inside the application virtual environment. Use GnuPG with a trusted local keyring and pinentry for Vault exchange, Poppler pdftotext for searchable PDFs, and Chrome for the browser suite.

```sh
python3 -m pip install 'cryptography>=44,<53' 'webauthn==3.0.1' 'authlib==1.9.12' 'requests>=2.32,<3' 'livekit-api==2.0.1' imageio-ffmpeg
NOTES_DIR=$(mktemp -d) HIGHHX_ROOM_BROWSER=1 HIGHHX_BROWSER_TESTS=1 HIGHHX_BROWSER_CHANNEL=chrome python3 -m unittest discover -s tests -v
```

### Standalone Vault

Use a private POSIX account. Run `python3 -m highhxapp.secure_vault --help` from the checkout. The optional `--vault NAME` precedes each subcommand. Start with `init`, then `add --generate` or `add --wordlist PATH` for nine random words from at least 4096 distinct ASCII words. Use `list` for IDs. The `health --corpus PATH` command checks supported password types against a local SHA1:count file. CSV imports cover login fields and leave the source unchanged. Protect the plaintext input separately.

For encrypted team copies, use a dedicated invitation per CLI membership. Run `team-join https://YOUR-HOST`, then add that membership under Collaboration → Workspace access → Teams. Verify team IDs, primary fingerprints and recipients over a separate trusted channel. Use `team-list` for the current revision. An administrator on the team runs `team-publish TEAM --revision 0 --signer FPR --recipient FPR --item ID` for the initial snapshot. Repeat recipient and item flags as needed. The reader uses `team-import TEAM --signer FPR`. Each publication replaces the current ciphertext up to 750 KB. The signed payload includes origin, room, team and revision. The client saves the signer and high-water mark in the encrypted vault. Imports add copies and never propagate deletions. Rotate by publishing to a new verified recipient list and changing compromised credentials. The server sees membership, timing, sizes and OpenPGP metadata. It cannot recall copies. First use and stale backups require independent revision verification.

For delegated recovery run `recovery-kit FILE --signer FPR --recipient FPR`. Possession of the file and recipient key grants immediate access. Keep them separate. Restore with `--vault NEW recover-kit FILE --signer FPR` and a new password. Only current active fields transfer. Use `backup FILE` and `--vault NEW restore FILE` with the existing master password for full state including history and attachments. No delayed release or independent security audit. Same-user desktop code lacks OS-enforced isolation from the CLI. Do not entrust production credentials to this build.

### Administration and meetings

Use services/identity.env.example only on the dedicated HTTPS listener. Provision the exact issuer subject in Workspace access or configure a separate SCIM bearer for /scim/v2/Users. Test with a disposable room first. Only Users and a limited patch vocabulary are supported. SAML and SCIM Groups remain open. A guest can register a discoverable passkey within five minutes of invitation redemption. This authenticates a room membership only. Device sessions expire after at most twelve hours.

For direct calls configure services/meet.env.example and services/turnserver.conf.example with matching random secrets. Relay-only mode requires a TURN URL. For SFU mode configure the WSS origin, key and secret and use a pinned HIGHHX_LIVEKIT_IMAGE with services/compose.meet.yml on Linux. Proxy HTTPS and WSS to loopback 7880, allow the configured RTC TCP and UDP ports, and configure the SFU's own relay service. The browser SDK is livekit-client 2.26.3 with its license in frontend. A single server is configured. No strict media E2EE, cloud recording or transcription is provided. Strict E2EE would prevent ordinary plaintext server recording and transcription.

Guest admission grants last two minutes. Maintenance uses the LiveKit admin API to remove revoked identities and repeats through the grant window. Removal is asynchronous and requires the original configured endpoint and working credentials. Check Workspace access for retries. An outage may leave clients connected. End pre-upgrade sessions before migration because earlier grants were untracked. Direct calls retain their four-peer limit. No actual external SFU, TURN or identity provider was exercised.

### Scoped verification

Room tests cover migration, virtual passkeys, direct browser calls, token grants, and queue retry with an injected provider failure. Identity tests exercise signed claims and SCIM scope locally. GnuPG tests exercise encrypted team transfer, scope mismatch, tampering, access removal and recovery to a fresh vault. A loopback TLS test uses two local vaults and an ephemeral certificate to check rejection before trust, invitation redemption, publication, import and replay refusal. Both vaults share the temporary GnuPG keyring. Independent devices remain untested. Project rules, image optimization and saved searches have targeted coverage. These checks do not establish acceptance of entire matrix rows.

Local macOS arm64, Python 3.14.7. Running `python3 benchmarks/room_delivery.py` with eight writers yielded 320 messages and 320 retries in 0.323 seconds, 0.303 CPU seconds, median 4.105 ms, p95 6.137 ms and 528384 database bytes. Running `python3 benchmarks/fts_search.py` yielded 44.901 ms cold and 10.988 ms warm. Neither measures internet delivery, meeting capacity or competitor performance.


### LiveKit attendance

Configure the webhook stanza in services/livekit.yaml with the application API key ID and the public collaboration HTTPS origin. Preserve the Authorization header and original request bytes through the proxy. The /livekit/events route accepts signed participant joins and departures up to 256 KiB. Keep both server clocks synchronized. Other events are ignored. The event ID cache lasts 25 hours and incoming attendance events older than 24 hours are rejected. Only identities issued by this application for the matching room are eligible. A missing departure leaves the duration unconfirmed.

Room administrators can open Meeting calendar, select Show room attendance and export the latest 500 visits as CSV. The report is room-wide. Each device visit counts separately. CSV uses UTC and escapes formula prefixes. Signed local SDK events exercise authentication and ordering. External webhook delivery remains unverified.

The owner can restrict screen sharing to administrators and the owner. Direct call controls react to the next policy poll. The SFU issues camera and microphone grants to eligible non-administrators and queues removal of incompatible grants when tightening the policy. A client can supply arbitrary video as camera input. These controls cannot prevent deliberate mislabeling or operating system capture.

In Meet the workspace owner opens Breakout groups to assign members and the owner to numbered sessions. Applying or clearing assignments ends current calls and rotates media channels. Participants rejoin manually and any waiting-room rules still apply. Documents, messages, files and attendance are room-wide. Existing peer connections between modified clients cannot be forcibly terminated by the signaling service. Signed grants for old channels cannot admit participants to new channels.

The migration test restores a populated collaboration v9 backup to a new file, reads it with the old schema, upgrades it again through v22, and checks policy preservation. Whole-root disaster recovery and production data upgrades remain unverified.

### Regression run on schema v22

133 tests passed in 45.521 seconds with no skips using the opt-in Chrome flags above. The CSV browser test downloaded the report and checked a formula-like participant name. Tests for the SFU used signed tokens and webhook events without live media routing. Two earlier Chrome timeouts did not recur after using the normal browser process model and a longer workbook action timeout. JavaScript syntax and git whitespace checks passed. Matrix status remains provisional.

## v24 scoped checks and v25 recording storage

These changes supersede earlier direct-call, invitation and recording notes. Migrations 23–25 add invitation aliases, recurring quiet hours and a local recording catalog. Stop the owner service and make a restricted full-root backup before upgrading. Do not expose the desktop owner HTTP listener. Use the dedicated HTTPS collaboration listener for other browsers.

### Direct meetings

With LiveKit settings unset, up to four devices per call use peer-to-peer WebRTC. HIGHHXAPP needs no subscription for this mode. The owner service still provides signaling. Other browsers need network access to the trusted HTTPS guest origin configured by HIGHHX_COLLAB_URL, HIGHHX_COLLAB_BIND, HIGHHX_COLLAB_CERT and HIGHHX_COLLAB_KEY. Internet access may require NAT traversal, TURN relay bandwidth, DNS and certificates. Direct calls can reveal peer network addresses. Larger groups need separately provisioned infrastructure. No production capacity claims have been verified.

Under Manage room access, choose a role and scope. Optionally set a 10–128 character password before creating an invitation. Share the link or enter the 16-character meeting code on the HTTPS origin with a display name. Send passwords separately. The server stores a salted scrypt verifier and hashes of both aliases. Redeeming either consumes the invitation. No HIGHHX account or installation is required. A room invitation grants access to that room's shared material. For meeting-only guests create a dedicated room without unrelated data. The waiting room governs call admission. Invitations expire after 24 hours and room session lifetime is a separate policy.

Direct-call owners and administrators can request local audio or video recording. Requesting counts as the host's consent. Other devices must explicitly approve. Declining, withdrawing consent, changing groups, losing a participant or admitting a new device cancels authorization. Pending requests expire after 90 seconds. Consent is intentionally volatile. Request and decision events are logged without recorded media. Active status is polled approximately every second. The client attempts to stop after four seconds without confirmation. Browser scheduling, network loss and already buffered frames can delay shutdown. This is not an instantaneous revocation guarantee. Modified clients and operating-system recording tools are outside application enforcement. Obtain permission before saving or sharing any recording.

The requesting browser mixes available audio tracks and composites the local preview and incoming video. MediaRecorder buffers locally and initiates a download on stop or near 256 MiB. A temporary download link remains for five minutes while the room is open. Leaving the page, a crash, limited memory or browser throttling can interrupt capture. Check the saved file before closing. SFU recording, server-side transcription, cloud recording and recording under strict E2EE remain unavailable.

### Owner recording library

In Collaboration → Meeting notes → Search transcript and review recording, select a local recording. Playback alone uses a browser object URL. Private recording library → Import selected recording explicitly copies WebM, MP4 or M4A files up to 512 MiB into .highhx-recordings under the notes root. Imports validate the container header, not the entire codec stream. Inputs must come from trusted sources. Files are stored without application-level encryption. Use encrypted storage, restrict filesystem access and exclude this directory from public sync. The library is independent of _assets. The owner can play, download, verify SHA-256, change retention or delete the imported copy. Default retention is 30 days. Zero disables expiry. Expired entries become unavailable immediately on lookup and the maintenance worker removes their files. Existing streams, original downloads and backups are unaffected.

Back up .highhx-recordings and .highhx-collaboration.sqlite3 together with the stopped notes root. Restore a matching pair and run Verify checksum. A crash during import can leave an unreferenced file. Preserve unknown files until reconciled with a known backup. Local owner routes include POST /api/recording_import?room=ID&days=30 with a percent-encoded X-Recording-Name header and raw media, POST /api/recordings with list, verify, retain or confirmed delete, and GET /api/recording_file?room=ID&id=ID with byte ranges. Room guests have no library endpoint.

Import UTF-8 SRT or WebVTT into Meeting notes to search passages, seek the selected local recording, view timed captions and export timed text. Plain notes support text search and export. Timed exports normalize cue numbering and timestamps and omit layout directives. This does not generate speech recognition. Save to Knowledge remains an explicit operation.

### Other changes

- Shared project moves can require owner approval per destination. Use Workflow to opt in and Approvals to review requests. Revision changes expire stale requests. Approval reruns workflow rules. Project storage remains v3 with an additive request table and trigger.
- Notification settings support one recurring daily quiet interval per room membership with an IANA time zone. Install tzdata on systems without an operating-system time zone database. Desktop notifications still require an open client.
- Image Studio supports named local presets and a 1–16 megapixel input cap per encoder. CLI users can set --max-mp. This controls admission, not total RAM usage.
- In the local Knowledge graph, focus a note and choose Suggest related notes. Suggestions exclude direct neighbors and rank matching uncommon words in the loaded titles and first 24000 characters. No note text is sent to an external service.
- The standalone Vault CLI accepts import-bitwarden FILE for plaintext JSON login and secure note entries. It imports the first URL and omits OTP, attachments, custom fields and passkeys. Retain an encrypted source backup and protect plaintext exports. The details command requires explicit terminal confirmation. No security parity or independent review is claimed.

## v26–28 moderation and verification

Passkey and OIDC sign-ins have an independent session ID visible to the guest and in the owner's Workspace access panel. Signing out a device invalidates its bearer token, removes its direct call and queues SFU removal. The same person can authenticate again. Revoke the membership to prevent further sign-ins. Owners can choose Disabled, Owner only, or Owner and administrators for direct recording requests. A policy change clears current consent and requires a new request. This policy does not disable external screen capture.

Use Report on a guest's message or a call participant. The workspace owner sees the reporter's membership ID, target, time, source and submitted reason in Workspace access → Private reports for this room. Review or dismiss there, and revoke membership separately when appropriate. Reports are not anonymous. Owner reports and reporting the workspace owner to an independent authority are separate concerns. The built-in flow cannot report the owner. Only current room reports are visible in the owner inbox, limited to 100 at a time with open reports first. Submission is limited to ten per hour per membership. Resolved records expire after 90 days. SFU reports validate assigned media channel and issued grants, without proof that the reported device transmitted media. No recording or message body is automatically attached.

The Chrome recording library check uses an actual loopback owner HTTP server with an isolated temporary notes directory. It generated an Opus clip, imported it, verified the checksum, played it, compared the downloaded bytes and deleted the copy. An earlier intercepted-request download was canceled. The owner-server test eliminated that routing dependency. Additional tests check range responses, denied access, interrupted and corrupt files, expiry, password-protected guest joins, role-restricted recording, withdrawal, breakout isolation, and decoding of both local recording modes. These tests use virtual browser media devices. No live SFU, TURN service, physical microphone, external IdP, independent audit or competitor load comparison was verified.

## v29 and v30 Connect

Guest members can use Block sender on another guest's message. This hides that sender's chat history, search results, chat files and alerts for the current membership in the room. Restore access under Notifications and privacy. Other members, shared notes, calls and the owner's moderation history are unaffected. Previously downloaded material remains accessible.

The owner can use Workspace access → Export this room’s chat to save an unencrypted ZIP. The owner POST /api/room_export?room=ID takes an empty body and requires X-Notes. The archive includes room.json, a chronological messages.jsonl file, aggregate polls and reactions, and chat attachments as files/ID.bin with original filenames in JSON. Deleted messages and records outside retention are excluded unless the retention cutoff is suspended by a hold. Private saves, access tokens, blocked lists and reports are excluded. The transcript limit is 64 MiB. Exports hold a database transaction while assembling the archive. Use a quiet period for large rooms.

Owners can set two 0–3600 second room cooldowns. The first controls time between guest posts. The second compares text after collapsing whitespace and case folding. A zero value disables that rule. The original per-minute ceiling remains. Owner and administrator posts bypass the optional cooldowns. Queued retries retain their nonce. Review pending sends can cancel a queued attempt without recalling a delivered message. Scheduled posts retain the original due time and show the earliest retry after a cooldown. The service rechecks membership and posting permission when delivering them.

## v31 offline transcription

Install FFmpeg or imageio-ffmpeg and whisper.cpp. Set HIGHHX_WHISPER_MODEL to the absolute path of a trusted local GGML model before starting HIGHHXAPP. HIGHHX_WHISPER_CLI optionally selects the whisper-cli executable. The application never downloads a model. Without a valid configuration the job reports an error. Only use a multilingual model with language auto-detection or translation to English. Model files and recordings are not included in the repository.

In Meeting notes open the private recording library, choose the speech language, confirm permission and select Transcribe locally on an imported recording. The worker checks the source digest, decodes at most two hours of audio into a temporary private WAV and runs whisper-cli with two CPU threads. Cancel from the job controls. Reopen the library on the same browser to resume progress monitoring. Generated WebVTT is limited to 200000 characters. Open captions replaces editor text after confirmation and attaches the recording to the player. Review recognized words and cue boundaries before export. Captions are stored in the local collaboration database and deleted with their library entry. Editor copies, notes, exports and backups have independent lifetimes. The service does not produce live captions, speaker identification or certified transcripts.

The owner job kind is transcription, with payload room, id, language and translate. Only recording IDs are returned in job results. Owner-only /api/recordings actions captions and remove_captions retrieve and delete stored captions. Removal requires confirmed set to true. Recognition subprocess output is suppressed. An interrupted job can be retried through the durable queue. Secure the database, temporary files and backups using operating-system access controls and disk encryption.

### Verification evidence

On macOS arm64 the regression run with guest Chrome, owner Chrome, GnuPG and the optional Python dependencies enabled passed 147 tests in 55.629 seconds with no skips. The separate local speech check used a synthetic English sentence containing the word project and a temporary whisper.cpp tiny.en model. The background engine produced timed WebVTT, verified a case-insensitive keyword match, omitted transcript content from its job result, and removed captions with the source in 0.942 seconds total for the transcription and validation stage. The Chrome workflow also imported the synthesized Opus recording, generated and opened its captions and deleted them successfully. These are short fixture checks. Accuracy, multilingual transcription, translation and long meeting throughput remain unmeasured.

Reproduce the speech checks using a permitted recording containing the word project and an installed model.

```sh
export HIGHHX_WHISPER_MODEL=/absolute/path/to/ggml-tiny.en.bin
export HIGHHX_TEST_SPEECH=/absolute/path/to/consented-english-sample.wav
python3 benchmarks/meeting_transcription.py "$HIGHHX_TEST_SPEECH" project
NOTES_DIR=$(mktemp -d) HIGHHX_BROWSER_TESTS=1 HIGHHX_BROWSER_CHANNEL=chrome python3 -m unittest discover -s tests -p test_commercial_views.py
```

## v32 recording chapters

Open a private recording, play it and expand Recording chapters. Enter a title and start and end times in seconds or take each time from the player. Chapters are independent of caption text. The owner can jump to a chapter, delete it, or export the list as chapters.vtt. On the owner /api/recordings endpoint, chapters, add_chapter and delete_chapter use a room and recording ID. Addition takes title, start_ms and end_ms. Deletion uses the chapter ID. The database rejects overlaps, nonpositive durations and times beyond 24 hours. The browser checks the recording duration when available. The server does not independently probe duration. Stored chapters and captions follow recording deletion, including retention cleanup. Restore the matching recording files and collaboration database together.

The model-enabled Chrome scenario passed with chapter entry, seek and WebVTT export, local transcription and cleanup. The synthetic clip is not a real-world speech accuracy benchmark. The room delivery replay benchmark on schema v32 measured 320 writes and 320 duplicate retries across eight writers in 0.331 seconds, 0.311 CPU seconds, median 4.244 ms, p95 6.093 ms, 647168 database bytes. FTS measured 45.049 ms cold and 10.719 ms warm. This tests local operations only.

Final v32 regression evidence for this checkpoint includes 147 tests in 56.373 seconds with zero failures or skips. The separate model-enabled Chrome test passed in 6.336 seconds. The 824 matrix IDs are unique. JavaScript syntax checks and git diff whitespace checks passed. No external infrastructure verification is included.

## v33 direct-call microphone labels and minutes

Before requesting audio or video recording, the host can enable microphone activity collection. Every participant must explicitly approve the labeled request. Ordinary approval cannot opt anyone in. The host receives ordered track slots after unanimous consent. A display name identifies the joined device only. The server retains a roster for up to 30 days plus the maintenance interval. Expired rosters cannot authorize imports. The timeline excludes names and carries sensitive activity metadata. Keep both downloads private.

Save the speaker timeline within five minutes. In Meeting notes, import the original media into the private library, select its JSON timeline and attach it. Transcribe locally and open with speaker labels. The room owner can remove the timeline independently. Attached names and intervals follow recording retention. Existing exports, drafts and backups require separate removal. The checksum detects file mismatches. Anyone able to edit a sidecar can also change its digest or activity, so the annotations are unsuitable as evidence of who spoke.

Direct calls sample input energy every 50 ms and merge gaps up to 200 ms. The 30,000 interval limit aborts timeline export if exceeded. Browser timer throttling, echo, background noise, shared microphones, delayed audio and silent speakers affect accuracy. Each cue shows all active slots or Unattributed. There is no biometric recognition, mono diarization, SFU attribution or measured speaker error rate. Final hashing requires memory for a copy of the media.

Summarize locally selects up to eight distinct passages, prioritizing explicit actions and decisions then recurring words. Review excerpts before saving them to the Knowledge Inbox. Find tasks recognizes explicit markers and allows manual correction before sending to Agile. The owner can save the full transcript separately.

### Local verification

- RoomTests.test_browser exercised three separate Chrome contexts, password and invitation joins, WebRTC video, host requests, participant approval and stop, FFmpeg decoding, three microphone slots, file digest and attendance. Browser devices were synthetic. Signaling used routed in-process requests. This measures neither WAN capacity nor TURN quality.
- RoomTests.test_speaker_consent covers migration from v32, explicit consent, duplicate names, overlap, silence, invalid spans, wrong digest, reopening, expiry and removal. CommercialBrowser.test_commercial_views imported an owner timeline fixture and opened labeled whisper.cpp output on synthesized speech. This separate model-enabled run took 8.865 s.
- MEET-077 local transcript export reproduced SRT text and times, and verified WebVTT header, times and content. MEET-081 manual chapters passed creation, seek, export and deletion in Chrome. LibraryTests checked anonymous access denial, room isolation, overlap rejection, reopening and cascade. These acceptance scopes cover local owner workflows.
- Local room_delivery.py ran eight writers, 320 messages and 320 replays in 0.405 s with 8.759 ms p95 write latency. meeting_transcription.py completed in 1.244 s. media_encoding.py exercises three runs per setting including analysis. See media-v33.jsonl for measured sizes and times. Optimized PNG grew on this fixture. These are local measurements only.
