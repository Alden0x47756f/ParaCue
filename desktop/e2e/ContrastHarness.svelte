<!-- Real workbench and dialog, served only by the isolated UI test. -->
<script>
  import Workbench from '../src/Workbench.svelte'
  import Dialogs from '../src/Dialogs.svelte'
  import { studio as s } from '../src/studio.svelte'
  s.caps = { local_contrast: true, modules: [], models: {}, cache: {} }
  s.item = {
    id: 's_ui',
    asset_id: 'a_ui',
    kind: 'video',
    name: '声画对照交互测试',
    created_ms: 100,
    status: 'completed',
    duration_ms: 45000,
    progress_ms: 45000,
    segment_id: 0,
    watermark_seq: 1,
    request: {
      source: { kind: 'asset', asset_id: 'a_ui', audio_track: 0 },
      range: { from_ms: 0, to_ms: null },
      channels: ['audio', 'visual'],
      modules: [],
      mode: 'batch',
      follow_player: false,
      subject: 'single',
      retention: { signals: true, transcript: true, media: true },
      sampling: {},
    },
    modules: [],
    backend: {},
  }
  s.page = 'work'
  s.position = 8100
  s.showPanel = false
  s.showTimeline = true
  window.studio = s
</script>

<Workbench />
{#if s.dialog !== 'none'}<Dialogs />{/if}
