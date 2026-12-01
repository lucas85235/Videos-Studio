// Tudo o que não precisa ser decidido para criar o vídeo, numa seção fechada que resume o que saiu do padrão.
import { Check, ChevronDown } from 'lucide-react';
import React from 'react';
import { LANGUAGES, type StyleItem, type VoiceChoice } from '../../api';
import { langLabel } from '../../labels';
import { Checkbox, Field, FieldGroup, Input, Select, Textarea } from '../../ui';
import { useVoiceCatalog, VoicePicker } from '../../voices';
import { DEFAULT_PRIMARY, TITLE_MAX } from './draft';
import { isStyleVoice } from './styleChoice';

/**
 * Nome curto do provedor de voz: "Gemini 3.8 Flash TTS (Google AI Studio)" → "Gemini", "Google Cloud TTS" → "Google
 * Cloud". Corta o que está entre parênteses e para na versão ou em "TTS".
 */
const providerShortName = (name: string) => {
  const words = name.replace(/\(.*?\)/g, ' ').trim().split(/\s+/);
  const end = words.findIndex((w, i) => i > 0 && (/\d/.test(w) || /^tts$/i.test(w)));
  return (end === -1 ? words : words.slice(0, end)).join(' ') || name;
};

/** "Roger - Laid-Back, Casual" → "Roger": o resumo só precisa do nome. */
const voiceShortName = (label: string) => label.split(' - ')[0];

const displayNames = new Intl.DisplayNames('pt-BR', { type: 'language' });

/** Nome do idioma, também dos códigos fora da lista que vêm de um canal ("en" → "Inglês"). */
const langName = (code: string) => {
  const known = langLabel(code);
  if (known !== code) return known;
  try {
    const name = displayNames.of(code) ?? code;
    return name.charAt(0).toUpperCase() + name.slice(1);
  } catch {
    return code; // não é um código de idioma
  }
};

export const ExtraOptions: React.FC<{
  open: boolean;
  onToggle: (open: boolean) => void;
  title: string;
  onTitle: (title: string) => void;
  brief: string;
  onBrief: (brief: string) => void;
  primary: string;
  onPrimary: (code: string) => void;
  extras: string[];
  onToggleExtra: (code: string) => void;
  style: StyleItem | undefined;
  /** Voz escolhida à mão ou que veio do canal; null: vale a do estilo. */
  voice: VoiceChoice | null;
  voiceFromChannel: boolean;
  onVoice: (voice: VoiceChoice) => void;
  autopilot: boolean;
  onAutopilot: (on: boolean) => void;
}> = (p) => {
  // Mesma consulta do VoicePicker (mesma chave): só lê o cache para mostrar o nome da voz.
  const catalog = useVoiceCatalog(p.primary, { purpose: 'final' });
  const styleVoice = p.style?.style.voice.voice ?? null;
  const defaultVoice: VoiceChoice | null = p.style && styleVoice ? { provider: p.style.style.voice.chain[0], voice: styleVoice } : null;
  const voice = p.voice ?? defaultVoice;
  // Nome humano da voz; null enquanto o catálogo não tem a voz (nunca o id técnico do provedor).
  const group = voice ? catalog.data?.providers.find((g) => g.id === voice.provider) : undefined;
  const found = group?.voices.find((v) => v.id === voice?.voice);
  const voiceName = group && found ? `${found.label} · ${providerShortName(group.name)}` : null;
  const ownVoice = p.voice !== null && !isStyleVoice(p.style, p.voice);

  const extraCount = p.extras.filter((c) => c !== p.primary).length;
  const langsSentence = extraCount
    ? `Serão ${extraCount + 1} vídeos: 1 original e ${extraCount} ${extraCount === 1 ? 'versão traduzida' : 'versões traduzidas'}.`
    : 'Só um vídeo, no idioma principal.';
  const primaryOptions = LANGUAGES.some((l) => l.code === p.primary) ? LANGUAGES : [{ code: p.primary, label: langName(p.primary) }, ...LANGUAGES];
  // Idiomas que vieram do canal (ou do rascunho) e não estão na lista padrão também viram chips, para poder tirá-los.
  const extraOptions = [
    ...LANGUAGES,
    ...p.extras.filter((c) => !LANGUAGES.some((l) => l.code === c)).map((c) => ({ code: c, label: langName(c) })),
  ].filter((l) => l.code !== p.primary);

  const otherPrimary = p.primary !== DEFAULT_PRIMARY;
  const summary = [
    p.title.trim() ? 'título' : null,
    p.brief.trim() ? 'briefing' : null,
    ownVoice ? (found ? `voz ${voiceShortName(found.label)}` : p.voiceFromChannel ? 'voz do canal' : 'voz escolhida') : null,
    otherPrimary ? langName(p.primary) + (extraCount ? ` + ${extraCount} ${extraCount === 1 ? 'idioma' : 'idiomas'}` : '') : null,
    !otherPrimary && extraCount ? `${extraCount + 1} idiomas` : null,
    p.autopilot ? null : 'sem gerar o roteiro',
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <details open={p.open} onToggle={(e) => p.onToggle(e.currentTarget.open)} className="group rounded-lg border border-line bg-card">
      <summary className="flex min-h-11 list-none items-center gap-2 rounded-lg px-3 py-2 text-sm hover:bg-raised [&::-webkit-details-marker]:hidden">
        <ChevronDown size={16} aria-hidden="true" className="shrink-0 -rotate-90 text-muted transition-transform group-open:rotate-0" />
        <span className="shrink-0 font-medium text-fg">Mais opções</span>
        {summary && !p.open ? <span className="min-w-0 truncate text-[13px] text-muted">{summary}</span> : null}
      </summary>
      {p.open ? (
        <div className="flex flex-col gap-4 border-t border-line p-4">
          <Field label="Título de trabalho" hint="Sem ele, vale o que você escreveu em cima. No vídeo longo, vira o 1º candidato a título.">
            <Input value={p.title} maxLength={TITLE_MAX} onChange={(e) => p.onTitle(e.target.value)} />
          </Field>
          <Field label="Briefing" hint="Ângulo, fatos que precisam aparecer, fontes, o que evitar.">
            <Textarea rows={3} value={p.brief} onChange={(e) => p.onBrief(e.target.value)} />
          </Field>
          <Field label="Idioma principal" hint="Do roteiro e da narração.">
            <Select value={p.primary} onChange={(e) => p.onPrimary(e.target.value)} className="w-full sm:w-80">
              {primaryOptions.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.label}
                </option>
              ))}
            </Select>
          </Field>
          <FieldGroup legend="Também gerar em" hint={`${langsSentence} Cada idioma a mais é traduzido e narrado de novo: gasta mais cota.`}>
            <div className="flex flex-wrap gap-1.5">
              {extraOptions.map((l) => {
                const on = p.extras.includes(l.code);
                return (
                  <button
                    key={l.code}
                    type="button"
                    aria-pressed={on}
                    onClick={() => p.onToggleExtra(l.code)}
                    className={`inline-flex min-h-8 items-center gap-1.5 rounded-md border px-2.5 py-1 text-[13px] transition-colors ${
                      on ? 'border-accent/60 bg-accent/10 text-fg' : 'border-line text-muted hover:border-line-strong hover:text-fg'
                    }`}
                  >
                    {on ? <Check size={14} strokeWidth={2.5} aria-hidden="true" className="text-accent" /> : null}
                    {l.label}
                  </button>
                );
              })}
            </div>
          </FieldGroup>
          {/* A dica do grupo só é lida ao entrar nele: aqui a contagem é anunciada quando muda. */}
          <p aria-live="polite" className="sr-only">
            {langsSentence}
          </p>
          {p.style ? (
            <FieldGroup
              legend="Voz do vídeo final"
              hint="Só é gravada quando você cria o vídeo; nas cenas, o rascunho usa uma voz local grátis. Ouça no ▶ e clique no nome para escolher."
            >
              <p className="text-[13px] text-muted">
                {p.voice ? (p.voiceFromChannel ? 'Padrão do canal' : 'Escolhida') : 'Padrão do estilo'}
                {voiceName ? (
                  <>
                    : <span className="font-medium text-fg">{voiceName}</span>
                  </>
                ) : null}
              </p>
              <div className="max-h-72 overflow-y-auto rounded-lg border border-line bg-canvas p-3">
                <VoicePicker lang={p.primary} purpose="final" value={voice} defaultVoice={styleVoice} onChange={p.onVoice} />
              </div>
            </FieldGroup>
          ) : null}
          <Checkbox
            checked={p.autopilot}
            onChange={p.onAutopilot}
            label="Gerar o roteiro agora"
            description={p.autopilot ? 'Usa o limite do seu plano do Claude.' : 'Nada é gerado agora: você gera o roteiro dentro do projeto quando quiser.'}
          />
        </div>
      ) : null}
    </details>
  );
};
