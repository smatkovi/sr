# SR — Sveriges Radio for MeeGo Harmattan

Swedish public radio on the Nokia N9 and N950: the live channels (P1, P2, P3,
P4 Stockholm, P4 Plus), programmes and episodes on demand, and downloads for
offline listening.

PySide / Qt 4.7 with a `com.nokia.meego` interface, based on
**[harbour-splay](https://github.com/attah/harbour-splay) by attah**.
Architecture-independent `.deb`, the same package serves both devices.

![icon](icons/sr-80.png)

## 1.4.4: clean shutdown

On the device (Python 2.6) the proxy printed tracebacks when the app stopped
it: the fetcher thread and the main thread both reaped wget, and the daemon
threads were still running while the interpreter tore down its modules. Now
wget is reaped once under a lock, and all threads are joined before exit.

## 1.4.3: fewer dropouts on live channels

Not the CPU: the stream is MP3 at ~150 kbit/s (despite the name
`p2-mp3-96`), which the N9 decodes on the side. The dropouts came from the
chain wget → proxy → gstreamer, which had almost no reserve and ended the
stream for good when wget lost the connection.

`stream_proxy.py` now

* runs wget on its own thread into a buffer and **restarts it after 6 s
  without data** (backoff 1–8 s), while gstreamer keeps playing;
* collects **~5 s before the first byte** goes to the player, so it starts
  with a reserve;
* **trims the repeated burst** after a reconnect. SR's server
  (`rocketstreamingserver` on `edge1.sr.se`) opens every connection with a
  burst of the last seconds, re-encoded per connection, so the bytes never
  match. The repeat is estimated as burst length minus the gap, using the
  byte rate measured on the previous connection, and cut at an MP3 frame
  header.

`tests/test_proxy.py` drives the proxy with `tests/fake_wget.py` (a stream
that stalls once and is re-encoded on reconnect); the seam is off by one
frame.

## 1.4.2: P2 stream moved

SR now redirects `srapi/2562.mp3` (P2) to `/reserv`, which answers 403, so P2
went silent. The P2 stream now lives under the old channel id 163
(`srapi/163.mp3` -> `live1.sr.se/p2-mp3-96`); the app keeps 2562 for the
schedule API and only plays the 163 stream.

## 1.4.1: SR's Akamai answers 403 to wget

The app went silent and showed no programme data. The cause is outside the
app: **SR's CDN rejects requests by their user agent.** With wget's own
`Wget/1.21`, every endpoint — the API and the audio streams, over `https` as
well as `http` — answers

```
HTTP/1.1 403 Forbidden
Server: AkamaiGHost
```

With any browser-like user agent the identical request returns 200. Measured
on the N950 on 15 October 2026:

| user agent | result |
| --- | --- |
| wget's default | 403, 0 bytes |
| empty | 403, 0 bytes |
| `Mozilla/5.0 … Firefox/128.0` | **200**, 746 bytes |
| `curl/8.5.0` | **200** |
| `Mozilla/5.0 (MeeGo; NokiaN9) … NokiaBrowser/8.5.0` | **200** |

It is not the address being blocked: a laptop on the same line, behind the
same public IP, got 200 throughout. So the fix is one flag, applied to every
`wget` call in `src/sr` and in `src/stream_proxy.py`:

```python
USER_AGENT = ("Mozilla/5.0 (MeeGo; NokiaN9) AppleWebKit/534.13 "
              "(KHTML, like Gecko) NokiaBrowser/8.5.0 Mobile Safari/534.13")

def wget_argv(*args):
    return [WGET, '--user-agent=' + USER_AGENT] + list(args)
```

The device's own browser agent is the honest choice here — it is, after all,
the device asking.

## Why wget at all, and why a proxy

Harmattan's **gstreamer has no TLS**: `souphttpsrc` was built without SSL and
answers every `https://` URI with `libsoup status code 6`. Qt 4.7's own
OpenSSL is from 2011 and cannot complete a modern handshake either. So the app
fetches through `/opt/wunderw/bin/wget`, which links a newer OpenSSL.

For audio that is not enough, because gstreamer has to be handed a plain
`http://` URI. Two cases, and they differ:

| | |
| --- | --- |
| **live channels** | `www.sverigesradio.se/topsy/direkt/srapi/<id>.mp3` now answers **302 → `https://live1.sr.se/…`** even when asked over port 80, so rewriting `https` to `http` no longer helps. These go through the loopback proxy: wget fetches, `stream_proxy.py` re-serves the bytes chunked as `http://127.0.0.1:<port>/stream`. |
| **episodes** | `static-cdn.sr.se` still serves the same file over plain `http` (verified: 200, 14 MB, and gstreamer reaches PLAYING). So `playEpisode` keeps the cheap `https` → `http` rewrite. |

The rewrite trick used to cover both, which is why older versions got away
without a proxy for live. That is no longer true — and it is the same wall ORF
put up earlier, so the two apps now use the same shape.

Also fixed in 1.4.1: the proxy started wget without `close_fds`, so the child
inherited the listening socket and kept the port occupied after the proxy
itself was gone.

## Layout

| path | what |
| --- | --- |
| `src/sr` | the application: backend, API client, playback |
| `src/stream_proxy.py` | loopback proxy that re-serves a stream as plain HTTP |
| `qml/main.qml` | the interface |
| `tools/build-deb.sh` | builds the `.deb`; takes the version from `src/sr` |
| `tools/mkdeb.py` | ar + tar packer — Harmattan's dpkg predates xz |
| `tools/release.sh` | publishes the package as a GitHub release |
| `tests/strompruefung.py` | fetches data and pulls live bytes, without the UI |
| `tests/test_proxy.py` | proxy against a fake stream: stall, reconnect, seam check (PC, Python 3) |

## Building and installing

```sh
tools/build-deb.sh                      # -> build/sr_1.4.4_all.deb
sudo dpkg -r sr                         # only if the OpenRepos build is installed
sudo aegis-dpkg -i /home/user/sr_1.4.4_all.deb
```

`aegis-dpkg`, not `dpkg` — otherwise aegis refuses to start anything from the
package. And aegis will not let a self-built package replace one that came
from OpenRepos, hence the removal first.

## Testing without the interface

```sh
python tests/strompruefung.py /opt/sr/sr
```

It calls the real `_fetchUrl`, then `playChannel(132)` (P1), and pulls bytes
from whatever proxy URL the app hands back — which separates "the data arrives"
from "the proxy serves audio" from "gstreamer plays it".

## License

The upstream project is GPL-3.0; this port keeps it. See [LICENSE](LICENSE).
