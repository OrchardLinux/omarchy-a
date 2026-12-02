# Dictation

The on-screen keyboard has a microphone key. Press it, speak, press it again:
what you said is typed where the cursor is, in any app.

![Dictating into a terminal on an iPad 5: the microphone key shows a moving wave while it records, then the text appears](images/dictation.gif)

Local speech recognition (Voxtype, Whisper) is too heavy for a 1-2 GB A-series
device, so the transcription is done by a speech-to-text provider you choose:
any service with an OpenAI-compatible transcription API, or a server of your
own. Nothing is recorded or sent anywhere until you set one up. The key then
tells you how.

## How it works

- The microphone key sends `XF86Dictate`; labwc runs `omarchy-dictation` for it
  (`~/.config/labwc/rc.xml`). A Bluetooth keyboard's dictation key does the
  same; its microphone-mute key stays a mute key.
- The first press records from the microphone (`pw-record`), and the key shows a
  moving wave. The second press stops it: the key goes back to normal at once,
  the recording's level is evened out (A-series microphones are quiet), sent to
  the provider, and the text is typed, followed by a space. It usually arrives
  in one to two seconds, most of it the provider's answer.
- Nothing pops up unless something fails: no provider, a key others can read, no
  microphone, or the provider's error, which the notification shows.
- `omarchy-dictation cancel` drops a recording without sending it.
- The recording is deleted as soon as it is sent. The audio goes to the provider
  you set up and nowhere else; read its privacy terms.

## Set up a provider

Create `~/.config/omarchy/dictation.conf`, one `key=value` per line, and make it
private, since it holds your key:

```sh
mkdir -p ~/.config/omarchy
nano ~/.config/omarchy/dictation.conf
chmod 600 ~/.config/omarchy/dictation.conf
```

| Setting | Meaning |
|---|---|
| `url` | The provider's transcription endpoint (it ends in `/audio/transcriptions`) |
| `model` | The provider's model name |
| `api_key` | Your key (the file must then be private: `chmod 600`) |
| `api_key_env` | Instead of `api_key`: the name of an environment variable that holds it |
| `language` | Optional: the language you speak, as an ISO-639-1 code (`en`, `de`, `ru`) |

Lines starting with `#` are comments. The next press of the key uses the file; no
restart is needed.

### DeepInfra

Create a key at [deepinfra.com](https://deepinfra.com/dash/api_keys). This is the
setup the recording above uses (NVIDIA Nemotron 3.5 Transcribe):

```ini
url=https://api.deepinfra.com/v1/openai/audio/transcriptions
model=nvidia/NVIDIA-Nemotron-3.5-Transcribe-30B-A4B
api_key=YOUR_DEEPINFRA_KEY
```

DeepInfra also serves Whisper (`openai/whisper-large-v3-turbo`).

### OpenAI

```ini
url=https://api.openai.com/v1/audio/transcriptions
model=gpt-4o-mini-transcribe
api_key=YOUR_OPENAI_KEY
```

`gpt-4o-transcribe` and `whisper-1` work as well.

### Groq

```ini
url=https://api.groq.com/openai/v1/audio/transcriptions
model=whisper-large-v3-turbo
api_key=YOUR_GROQ_KEY
```

### OpenRouter

```ini
url=https://openrouter.ai/api/v1/audio/transcriptions
model=openai/whisper-large-v3
api_key=YOUR_OPENROUTER_KEY
```

Its list of transcription models: `https://openrouter.ai/api/v1/audio/transcriptions/models`.

### A server of your own

A [whisper.cpp](https://github.com/ggml-org/whisper.cpp) server
(`whisper-server --inference-path /v1/audio/transcriptions`) or any other
OpenAI-compatible server on a stronger computer in your network needs no key:

```ini
url=http://192.168.1.10:8080/v1/audio/transcriptions
model=whisper-1
```

## Troubleshooting

- **Nothing happens on the key:** labwc reads `rc.xml` when it starts. A home
  made before this feature gets the binding by a migration at the next login;
  log out and in once.
- **A notification names a problem:** run `omarchy-dictation` twice in a
  terminal (speak in between) to see the whole error.
- **The text is wrong or cut short:** set `language`, and speak a moment
  longer before the second press.
- **Test the provider without the keyboard:**

  ```sh
  pw-record --rate 16000 --channels 1 --format s16 /tmp/test.wav   # speak, then Ctrl+C
  curl -H "Authorization: Bearer YOUR_KEY" -F model=MODEL -F file=@/tmp/test.wav URL
  ```
