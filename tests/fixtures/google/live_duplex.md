## Gemini Live Duplex 1 {#gemini-live-duplex-1}

*[`gemini-live-duplex-1`](/docs/models/gemini-live-duplex-1)*

[Try it in Google AI Studio](https://aistudio.google.com/live?model=gemini-live-duplex-1)

Full-duplex audio-visual peer model released on `v1beta` via
the Live Interactions API (WebRTC and WebSocket). Available on both the Free
and Paid tiers.

<table>
<thead>
<tr>
<th>

Feature

</th>
<th>

Free Tier

</th>
<th>

Paid Tier, in USD

</th>
</tr>
</thead>
<tbody>
<tr>
<th>

Session time: audio

</th>
<th>

Free of charge

</th>
<th>

$0.09 per minute, billed per second*

</th>
</tr>
<tr>
<td>

Session time: audio + video (1 FPS)

</td>
<td>

Free of charge

</td>
<td>

$0.105 per minute, billed per second ($0.09 audio + $0.015 video)*

</td>
</tr>
<tr>
<td>

Session time: standby

</td>
<td>

Not available

</td>
<td>

$0.02 per minute (coming soon; see [Standby billing](/docs/models/gemini-live-duplex-1#standby-billing))

</td>
</tr>
<tr>
<td>

Thinking input (text)

</td>
<td>

Free of charge

</td>
<td>

$1.50 per 1M tokens

</td>
</tr>
<tr>
<td>

Thinking output (including thoughts and function calls)

</td>
<td>

Free of charge

</td>
<td>

$7.50 per 1M tokens

</td>
</tr>
<tr>
<td>

Context caching (thinking input)

</td>
<td>

Free of charge

</td>
<td>

$0.075 per 1M tokens (implicit caching only, 95% discount)

</td>
</tr>
<tr>
<td>

Grounding with Google Search

</td>
<td>

Supported

</td>
<td>

5,000 free search requests per month (shared across all Gemini 3 and newer models),
then $14 per 1,000 requests (subject to a [daily cap](/docs/pricing#pricing-for-tools) of 1,500 requests per day).

</td>
</tr>
<tr>
<td>

Used to improve our products

</td>
<td>

[Yes](/docs/terms)

</td>
<td>

[No](/docs/terms)

</td>
</tr>
</tbody>
</table>

* `gemini-live-duplex-1` (released on `v1beta`) is available
on both the Free and Paid tiers and is not intended for always-on applications.
See [Rate limits](/docs/rate-limits#gemini-live-duplex-1) for concurrent-session
limits.

### How billing works {#duplex-billing}

`gemini-live-duplex-1` bills on two meters: **session time** for the live
conversation and **thinking tokens** for background reasoning and tool calls.

*   **Session time:** You pay per second (rounded down to whole seconds) from
    the moment the session connects until it disconnects. This covers
    everything the model hears, sees, and says, including silence while the
    session is open. Each second with an active 1 FPS video frame bills at the
    audio + video rate instead of the audio rate.
*   **Thinking tokens:** When the model reasons in the background or calls a
    tool, you pay for that reasoning as text input, cached input, and output
    tokens (including thoughts and function calls). Audio and video the model
    already processes in the session aren't billed again as tokens.
*   **Grounding with Google Search:** Billed per search query at the rates
    above.

| Situation | What you pay |
| --- | --- |
| Connected, talking or silent | Audio (or audio + video) rate, per second |
| Ended (`interaction.complete`) or detached (`interaction.disconnect`) | $0 |
| WebRTC session ends with no conversation | 15-second minimum, charged once per `interaction.id` |
| WebSocket session | Exact whole seconds (no minimum) |
| Setup fails (capacity, auth, or invalid request) | $0 |

**Example:** A 10-minute audio-only call costs $0.90 for session time plus the
thinking tokens it uses.

**Track your usage:** The server reports cumulative `total_audio_seconds`,
`total_audio_video_seconds`, and thinking token counts on
`interaction.status_update` (about every 15 seconds) and on the terminal
`interaction.completed` or `interaction.cancelled` event.

### Standby billing (coming soon) {#standby-billing}

A lower standby rate ($0.02 per minute) is coming soon. You'll be able to opt in with an idle
timeout: after the conversation has been quiet for that long, the session enters
standby, and it wakes automatically when the user speaks or your app sends
input. Standby will launch for WebRTC first, followed by WebSocket.

Until standby is available, an open session bills at the full session rate even
when nobody is speaking. To control cost, call `interaction.complete`
(`session.complete()`) when the conversation ends or the user leaves (idle or
detached `gemini-live-duplex-1` sessions also terminate automatically after the
60-second `session_idle_timeout`).


## Pricing for tools {#pricing-for-tools}

Tools are priced at their own rates, applied to the model using them. Check the
[Models](/docs/models) page for which tools are available to each model.

<table>
<thead>
<tr>
<th>

Feature

</th>
<th>

Free Tier

</th>
<th>

Paid Tier, per 1M tokens in USD

</th>
</tr>
</thead>
<tbody>
<tr>
<th>

[Google Search](/docs/google-search#pricing)

</th>
<th>

500 RPD free (limit shared for Flash and Flash-Lite).    
Not available for Pro.

</th>
<th>

Gemini 2.5 models:    
1,500 RPD free (limit shared for Flash and Flash-Lite).    
Then $35 / 1,000 grounded prompts    
Gemini 3 and newer models:    
5,000 free search requests per month (shared across all Gemini 3 and newer
models), then $14 per 1,000 requests. (Subject to a default daily cap of
1,500 requests per day (RPD) per project on the Gemini Developer API.)

</th>
</tr>
<tr>
<td>

[Google Maps](/docs/maps-grounding#pricing-and-rate-limits)

</td>
<td>

500 RPD    
Not available for Pro.

</td>
<td>

Gemini 2.5 models:    
1,500 RPD free (limit shared for Flash and Flash-Lite)    
10,000 RPD free for Pro.    
Then $25 / 1,000 grounded prompts    
Gemini 3 and newer models:    
5,000 requests per month (free, shared across all Gemini 3 and newer models), then
$14 / 1,000 search queries.

</td>
</tr>
<tr>
<td>

[Code execution](/docs/code-execution#billing)

</td>
<td>

Free of charge

</td>
<td>

Code execution is billed at the standard token rates for the selected model.
  
Costs are determined solely by tool usage; no charges accrue for session    
runtime. Generated code and execution results are billed as **Output    
tokens** when created, and as **Input tokens** when used by the model in    
its iterative reasoning process.

</td>
</tr>
<tr>
<td>

[URL context](/docs/url-context#limitations)

</td>
<td>

Free of charge

</td>
<td>

Charged as input tokens per model pricing.

</td>
</tr>
<tr>
<td>

[Computer use](/docs/computer-use)

</td>
<td>

Not available

</td>
<td>

Charged as regular tokens per model pricing (e.g., standard [Gemini 3.8
Flash](/docs/pricing#gemini-3.8-flash) pricing).

</td>
</tr>
<tr>
<td>

[File search](/docs/file-search#pricing)

</td>
<td>

Free of charge

</td>
<td>

Charged for embeddings at [Gemini Embedding](/docs/pricing#gemini-embedding)
($0.15 / 1M tokens) or
[Gemini Embedding 2](/docs/pricing#gemini-embedding-2) rates.   
Retrieved document tokens charged as regular tokens per model pricing.

</td>
</tr>
<tr>
<td>

[Tool retrieval](/docs/tool-retrieval#pricing)

</td>
<td>

Free of charge

</td>
<td>

No separate charge. The deferred tool list, the tool search instructions, and loaded tool schemas are charged as input tokens per model pricing. Each server-side tool search runs an extra model call whose prompt is reported as tool-use tokens and charged at the input token rate.

</td>
</tr>
<tr>
<td>

[Custom Tools endpoint (Gemini 3.1 Pro Preview)](/docs/models/gemini-3.1-pro-preview)

</td>
<td>

Not available

</td>
<td>

Same as [Gemini 3.1 Pro Preview](/docs/pricing#gemini-3.1-pro-preview)
pricing

</td>
</tr>
</tbody>
</table>

