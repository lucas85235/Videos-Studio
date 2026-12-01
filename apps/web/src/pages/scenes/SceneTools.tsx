/* Ferramentas avançadas da revisão das cenas: os cortes e efeitos da cena que está no vídeo, a voz do rascunho, as faixas
 * da trilha e a conferência do áudio. Vivem dentro da tela das cenas porque andam junto com o vídeo dela. */
import { AudioLines, AudioWaveform, Music, Scissors } from 'lucide-react';
import React, { useState } from 'react';
import type { MusicUsed, ProjectDetail } from '../../api';
import { Tabs, tabPanelProps } from '../../ui';
import { useCurrentSceneId, useEditor } from '../editor/state';
import { DraftVoiceSection, MusicPanel } from '../project/delivery/AudioPanels';
import { AudioCheckPanel } from '../project/delivery/audio/AudioCheckPanel';
import { humanizeWarning, isMusicWarning } from '../project/delivery/shared';
import { EditTrackPanel } from '../project/EditTrack';
import type { ProjectTab } from '../project/types';

type Tool = 'cortes' | 'voz' | 'trilha' | 'audio';
const PREFIX = 'cenas-ferramentas';

export const SceneTools: React.FC<{ detail: ProjectDetail; busy: boolean; lang: string; goTo?: (tab: ProjectTab) => void }> = ({ detail, busy, lang, goTo }) => {
  const { view, clock } = useEditor();
  const current = useCurrentSceneId();
  const [tool, setTool] = useState<Tool>('cortes');
  const warnings = (detail.outputs.preview?.warnings ?? []).map((w) => humanizeWarning(w, detail.doc)).flatMap((w) => (w.kind === 'other' && isMusicWarning(w.raw) ? [w] : []));
  const show = (seconds: number) => {
    clock.seek(seconds + 0.02);
    document.querySelector('[aria-label="Revisão das cenas"]')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  };
  return (
    <section aria-label="Ferramentas das cenas" className="rounded-xl border border-line bg-card">
      <Tabs
        idPrefix={PREFIX}
        ariaLabel="Ferramentas das cenas"
        className="px-2"
        active={tool}
        onChange={(id) => setTool(id as Tool)}
        tabs={[
          { id: 'cortes', label: 'Cortes', icon: Scissors },
          { id: 'voz', label: 'Voz do rascunho', icon: AudioLines },
          { id: 'trilha', label: 'Trilha', icon: Music },
          { id: 'audio', label: 'Conferir o áudio', icon: AudioWaveform },
        ]}
      />
      <div {...tabPanelProps(tool, PREFIX)} className="p-4">
        {tool === 'cortes' ? (
          <EditTrackPanel
            detail={detail}
            lang={lang}
            currentSceneId={current}
            disabled={busy}
            goTo={goTo}
            onSeekScene={(id) => {
              const scene = view.scenes.find((s) => s.id === id);
              if (scene) show(scene.t);
            }}
            onSeekSeconds={show}
          />
        ) : null}
        {tool === 'voz' ? <DraftVoiceSection detail={detail} busy={busy} lang={lang} /> : null}
        {tool === 'trilha' ? <MusicPanel detail={detail} busy={busy} warnings={warnings} used={view.music.used as MusicUsed | null} /> : null}
        {tool === 'audio' ? <AudioCheckPanel detail={detail} lang={lang} ready={Boolean(view.audio.mix)} /> : null}
      </div>
    </section>
  );
};
