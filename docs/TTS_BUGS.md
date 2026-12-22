# TTS & Voice Dictation Bug Audit

Comprehensive audit of `backend/app/voice/tts.py`, `backend/app/voice/routes.py`, `web/src/components/VoiceCallBar.tsx`, and `web/src/components/ChatView.tsx`.

---

## Critical Bugs

### 1. Gemini TTS API key leaked in server logs
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L108)
- **Evidence (live log):**
  ```
  HTTP Request: POST https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key=AQ.Ab8RN6... "HTTP/1.1 200 OK"
  ```
- **Cause:** The key is passed via `params={"key": api_key}`, which `httpx` logs verbatim at `INFO` level.
- **Fix:** Send the key in the `x-goog-api-key` HTTP header instead of a URL query parameter.

### 2. Clicking Sound button while voice call is active plays two audio streams simultaneously (overlap / echo)
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L682-L744) & [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L180-L209)
- **Cause:** `ChatView.dictateAudioRef` and `VoiceCallBar.currentAudioRef` are completely separate `Audio` elements with no shared audio controller. Starting dictation does not stop live voice-call playback (and vice versa). Both can also call `window.speechSynthesis.cancel()` on each other's behalf, leaving the other component's React state stuck at `"speaking"`.
- **Fix:** Centralize playback or coordinate stop callbacks so only one audio source can play at a time.

### 3. Missing `AbortController` / stale request race in `handleDictateMessage`
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L707-L727)
- **Cause:** User clicks Listen on Message A (slow Gemini TTS call starts), then clicks Stop or Listen on Message B. Message A's `fetch("/api/voice/speak")` is never aborted; when it resolves 5–20 seconds later, it **overwrites** `dictateAudioRef.current`, calls `audio.play()`, and hijacks `speakingMsgId` back to Message A — playing audio the user already stopped or replaced!
- **Fix:** Store an `AbortController` + monotonic request ID in refs. Abort prior requests in `stopDictation()` and check the request ID before playing/updating state.

### 4. Gemini TTS silently truncates replies at 380 characters (mid-sentence cut-off)
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L92-L93)
- **Cause:** `spoken = spoken[:380].rsplit(" ", 1)[0]` chops off longer assistant replies mid-thought with no ellipsis, sentence boundary, or chunking — so the user hears half a reply while reading the full text.
- **Fix:** Split at sentence boundaries or synthesize long text in chunks and concatenate PCM frames before wrapping in WAV.

### 5. `tts.py` cache key ignores `380`-char truncation & uses wrong key for Piper fallback
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L190-L217)
- **Cause:** Cache key hashes `f"{GEMINI_TTS_MODEL}:{GEMINI_TTS_VOICE}:{spoken}"` (full untruncated text). If Gemini fails once and Piper succeeds, the cache stores Piper audio under the **Gemini** key — permanently preventing Gemini TTS from ever being retried for that message even after Gemini recovers! Also, two different long texts sharing the first 380 characters make redundant API calls instead of sharing a cache hit.
- **Fix:** Store fallback (Piper) results under a separate `piper:{voice}:{spoken}` key or skip caching fallback results in the Gemini namespace.

### 6. Live voice call does NOT populate `ChatView`'s `audioCacheRef`
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L600-L668) & [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L181-L194)
- **Cause:** `VoiceCallBar` revokes the WAV blob URL immediately in `audio.onended` (`URL.revokeObjectURL(url)`), never passing the WAV `Blob` back to `ChatView`'s `audioCacheRef`. Replaying a voice-call message via the Sound button always hits `/api/voice/speak` over the network instead of playing instantaneously from client cache.
- **Fix:** Pass the WAV blob from `VoiceCallBar` to `ChatView` so `audioCacheRef.set(asstId, url)` is populated on the first voice play.

---

## High-Severity Bugs

### 7. Browser `speechSynthesis` plays **twice** when `utter.onend` races or when `audio.play()` throws
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L715-L741)
- **Cause:** Inside the `try { ... await audio.play(); return; } catch { ... }` block, if the browser blocks autoplay (`NotAllowedError`) or playback fails, the `catch` swallows the error and **immediately falls through to `window.speechSynthesis.speak(utter)`**, even though `res.status === 200` succeeded and cached a valid Gemini WAV!
- **Fix:** Separate the network fetch `try/catch` from the `audio.play()` `try/catch` so a playback error doesn't trigger duplicate browser TTS narration.

### 8. `POST /api/voice/speak` has no deduplication for concurrent identical requests (thundering herd)
- **Location:** [routes.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/routes.py#L70-L76) & [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L190-L217)
- **Cause:** `_tts_cache_lock` is released before calling `synthesize_gemini_wav()`. If a user double-clicks or two tabs request the same text before the first finishes (Gemini TTS takes 8–30s), **both** trigger separate paid/rate-limited Gemini TTS HTTP calls.
- **Fix:** Track in-flight cache keys with per-key `threading.Event` or `asyncio.Future` so concurrent callers await the single in-flight request.

### 9. Blocking synchronous `httpx.post` inside `asyncio.to_thread` cannot be cancelled on WebSocket `interrupt` or `end`
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L108) & [routes.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/routes.py#L185)
- **Cause:** `asyncio.to_thread(tts.synthesize_with_fallback, reply_text)` blocks a worker thread for up to **45 seconds**. Even if the user clicks **End Call** or **Interrupt**, the Python thread keeps running the HTTP request and holds the threadpool slot until Gemini responds or times out.
- **Fix:** Switch `synthesize_gemini_wav` to `httpx.AsyncClient` so `task.cancel()` immediately aborts the HTTP socket.

### 10. `VoiceCallBar` `new Audio(url)` + `URL.revokeObjectURL(url)` leak if `stopPlayback()` runs before `onended`
- **Location:** [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L104-L113) & [L184-L199](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L184-L199)
- **Cause:** When the user clicks **Stop Narration** or **End**, `stopPlayback()` sets `currentAudioRef.current.src = ""` without calling `URL.revokeObjectURL(url)`, leaking the WAV blob in browser memory (hundreds of KB per turn).
- **Fix:** Store `currentObjectUrlRef` and revoke it inside `stopPlayback()`.

### 11. `audio.play()` on WebSocket `ArrayBuffer` triggers `finishPlaybackAndReactivate()` prematurely on autoplay block, leaving no audible reply
- **Location:** [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L204-L208)
- **Cause:** If the browser blocks `audio.play()` (common after long async LLM/TTS delays that expire user-gesture activation), the `catch` silently calls `finishPlaybackAndReactivate()`, showing zero error and never falling back to `speechSynthesis` or offering a visible "Play" retry.
- **Fix:** Pre-unlock an `AudioContext` or persistent `<audio>` element during the user's **Voice** button click gesture, and surface a clear fallback/error if `play()` is still rejected.

### 12. `audioCacheRef` holds object URLs forever within a chat session, even after `New chat`
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L763-L771)
- **Cause:** `newChat()` clears `messages`, but never calls `stopDictation()` or revokes/clears `audioCacheRef.current`. Audio from the old conversation can keep playing after starting a new chat, and old WAV blobs remain leaked in memory.
- **Fix:** Call `stopDictation()`, revoke all blob URLs, and clear `audioCacheRef.current` inside `newChat()`.

### 13. Gemini TTS prompt text occasionally causes non-audio response or `KeyError`/`IndexError` caught silently
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L113)
- **Cause:** Assumes `data["candidates"][0]["content"]["parts"][0]["inlineData"]` always exists. If Gemini returns a safety block (`finishReason: "SAFETY"`), text-only part, or empty `candidates`, it raises `KeyError`/`IndexError` and only logs a terse warning without recording the actual `finishReason` or HTTP details.
- **Fix:** Safely check `candidates`, `finishReason`, and search all `parts` for `inlineData`, logging clear diagnostic details.

### 14. In-memory `_tts_cache` ignores Gemini TTS rate/timeout failures & retries slowly on every single click
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L199-L217)
- **Cause:** When Gemini TTS is rate-limited (`429`) or timing out (`ReadTimeout`), `synthesize_with_fallback` waits the full `45s` timeout on **every** turn/click before falling back to browser TTS — making the UI appear frozen for 45 seconds!
- **Fix:** Add a short circuit breaker (e.g., after a `429` or timeout, skip Gemini TTS for 60s and fall back immediately to Piper/browser).

---

## Medium-Severity Bugs

### 15. `clean_text_for_speech` leaves markdown links, bullet prefixes, emojis, and raw IDs intact
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L60-L68)
- **Cause:** Only strips `**bold**`, `*italic*`, `` `code` ``, `#`, and replaces `₹`. Leaves:
  - Dish/restaurant IDs (`D0011`, `R045`) spoken letter-by-letter awkwardly
  - Numbered/bullet prefixes (`1. `, `- `) and underscores (`tree_nut`)
  - Markdown links `[text](url)` and HTML entities
  - Emojis (`★`, `⚠`, `✓`) read literally
  - Unmatched single asterisks or `₹` without trailing space normalization (`₹228` → `rupees 228`)
- **Fix:** Improve text normalization (strip emojis, convert `_` to spaces in allergen words, collapse markdown links to label text, skip raw catalog IDs like `(dish D0011)`).

### 16. `ChatView.tsx` browser `speechSynthesis` fallback doesn't use `clean_text_for_speech`
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L735) & [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L251)
- **Cause:** Uses only `.replace(/[*#`]/g, "")`, so browser fallback literally reads `"rupee sign 228"` or skips `₹`, unlike the backend cleaner.
- **Fix:** Share a small `cleanTextForSpeech` helper in frontend TypeScript matching backend normalization.

### 17. `VoiceCallBar` `ws.onmessage` triggers `flushPendingEvents()` on `tts_end` via an uncancelled `300ms` `setTimeout`
- **Location:** [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L263-L272)
- **Cause:** If the user ends the call or starts a new turn within 300ms, the timeout still fires after unmount/reset and calls `flushPendingEvents()`.
- **Fix:** Store the timer ID in a ref and clear it in `cleanup()` and when `audio` / `speechSynthesis` begins.

### 18. Sound button stays permanently enabled with no error feedback if `/api/voice/speak` returns `401` / `500`
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L708-L730)
- **Cause:** Any non-200 response (even `401 Unauthorized` after session expiry) silently falls through to browser `speechSynthesis` with no toast or error message.
- **Fix:** Handle `401`/`429`/`500` distinctly; log/display a concise message when auth fails.

### 19. `dictateAudioRef` `onended` / `onerror` can clear `speakingMsgId` for a *different* message
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L697-L698) & [L723-L724](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L723-L724)
- **Cause:** `audio.onended = () => setSpeakingMsgId(null)` doesn't check whether `dictateAudioRef.current === audio`. A late event from an older audio object can reset the active icon of a newer message.
- **Fix:** Guard with `if (dictateAudioRef.current === audio) setSpeakingMsgId(null)`.

### 20. `SpeechSynthesis` ignores errors on Chrome when text > ~200 chars or no voices are loaded yet
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L734-L741) & [VoiceCallBar.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/VoiceCallBar.tsx#L249-L257)
- **Cause:** Chrome's `window.speechSynthesis` has a known bug where long utterances silently stop firing `onend` after ~15s, which leaves `VoiceCallBar`'s `turn_locked` **permanently stuck** and both mic & chat input disabled until the user clicks **Stop Narration** or refreshes!
- **Fix:** Chunk browser `speechSynthesis` utterances by sentence (<180 chars) and add a safety watchdog timer that calls `finishPlaybackAndReactivate()` if playback hangs.

### 21. Gemini TTS `sample_rate` regex fails if `mimeType` has spaces or lowercase variants
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L121)
- **Cause:** `re.search(r"rate=(\d+)", mime)` won't match `rate = 24000` or alternate casing (`RATE=24000`).
- **Fix:** Use `re.search(r"rate\s*=\s*(\d+)", mime, re.I)`.

---

## Low-Severity Bugs & Code Quality Issues

### 22. `dictate` `Button` shows `Stop` icon while playing, `Loader2` while loading, `Volume2` idle — but lacks `aria-label` / clear accessibility state
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L870-L886)
- **Fix:** Add `aria-label` and `aria-pressed={speakingMsgId === m.id}`.

### 23. `ChatView.tsx` calls `fetch("/api/voice/speak")` directly instead of using `api.ts` helper
- **Location:** [ChatView.tsx](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/web/src/components/ChatView.tsx#L709)
- **Cause:** Bypasses consistent error handling / headers in `web/src/api.ts`.
- **Fix:** Move to `api.speak(text, signal)` in `web/src/api.ts`.

### 24. `POST /api/voice/speak` caps input at `max_length=2000`, but Gemini TTS truncates at `380` — silent mismatch
- **Location:** [routes.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/routes.py#L67) vs [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L92)
- **Fix:** Align both limits via chunked synthesis.

### 25. `VoiceCallBar` `onGenieEvent` receives `done` / `cart` / `preview` only after TTS finishes (45s delay on timeout!)
- **Location:** [routes.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/routes.py#L174-L197)
- **Cause:** Because *all* events (including `cart`, `preview`, `order_status`) are buffered behind the TTS call, if Gemini TTS hangs for 45 seconds, the user's cart & order status UI stays completely stale for 45 seconds even though the MCP tool already succeeded.
- **Fix:** Emit state-mutation events (`cart`, `preview`, `order_status`) immediately, and buffer only the assistant text (`token`) + `done` to sync with audio playback.

### 26. `gemini_tts_key.txt` is read from disk on **every** `gemini_tts_available()` and `synthesize_gemini_wav()` call
- **Location:** [tts.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/tts.py#L38-L46)
- **Cause:** Unnecessary synchronous filesystem I/O inside request paths (called up to 3× per synthesis!).
- **Fix:** Cache the key in memory with mtime-based reload or once at startup.

### 27. `POST /api/voice/speak` returns `audio/wav` with no `Cache-Control` or `X-TTS-Engine` header
- **Location:** [routes.py](file:///c:/Users/dpaya/OneDrive/Desktop/food_ordering_app/backend/app/voice/routes.py#L75)
- **Cause:** Harder to debug in browser DevTools whether audio came from Gemini cache, fresh Gemini call, or Piper fallback.
- **Fix:** Return `headers={"X-TTS-Engine": engine, "Cache-Control": "private, max-age=3600"}` (no sensitive data).
