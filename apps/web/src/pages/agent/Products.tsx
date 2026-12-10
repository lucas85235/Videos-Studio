import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronDown, ChevronUp, Copy, Download, ExternalLink, FileUp, Package, Pencil, Sparkles, X } from 'lucide-react';
import React, { useRef, useState } from 'react';
import { api, type Channel } from '../../api';
import {
  AGENT_KEY,
  AGENT_PRODUCTS_KEY,
  agentApi,
  productPageUrl,
  type InfoProduct,
  type ProductAsset,
  type ProductLaunch,
  type ProductStatus,
} from '../../apiAgent';
import { Badge, type BadgeTone, Button, Empty, ErrorBox, Field, Input, ProgressBar, Section, Select, Skeleton, Spinner, Textarea, errorMessage, formatRelative, useToast } from '../../ui';
import { useCopy } from '../ops/common';

const STATUS_TONES: Record<ProductStatus, BadgeTone> = {
  gerando: 'info',
  hipotese: 'warn',
  validando: 'info',
  produzindo: 'info',
  pronto: 'warn',
  a_venda: 'good',
  pausado: 'neutral',
  descartado: 'neutral',
  falhou: 'bad',
};
const PLATFORMS = ['Hotmart', 'Kiwify', 'Eduzz', 'Stripe', 'Gumroad'];

const brl = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' }));
const date = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('pt-BR') : '—');

const Block: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="flex flex-col gap-1">
    <h4 className="text-xs font-medium uppercase tracking-wide text-subtle">{title}</h4>
    <div className="text-[13px] text-muted">{children}</div>
  </div>
);

const useRefresh = (id?: string) => {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: AGENT_PRODUCTS_KEY });
    if (id) qc.invalidateQueries({ queryKey: [...AGENT_PRODUCTS_KEY, id] });
    qc.invalidateQueries({ queryKey: AGENT_KEY });
  };
};

/** A ação do agente que espera você (validar, produzir, lançar, descartar), com aprovar e recusar ali mesmo. */
const Waiting: React.FC<{ p: InfoProduct }> = ({ p }) => {
  const { toast } = useToast();
  const refresh = useRefresh(p.id);
  const w = p.waiting;
  const [price, setPrice] = useState(String(w?.args.preco_brl ?? p.price_brl ?? ''));
  const approve = useMutation({
    mutationFn: () => {
      const edited = w?.kind === 'validar_produto' && Number(price) !== Number(w.args.preco_brl) ? { preco_brl: Number(price) } : null;
      return agentApi.approve(w!.id, { args: edited });
    },
    onSuccess: (a) => {
      refresh();
      toast(a.status === 'executada' ? { tone: 'good', title: 'Feito', description: String(a.result.texto ?? a.label) } : { tone: 'bad', title: 'Aprovada, mas não deu', description: a.error ?? '' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível aprovar', description: errorMessage(e) }),
  });
  const reject = useMutation({
    mutationFn: () => agentApi.reject(w!.id),
    onSuccess: () => {
      refresh();
      toast({ title: 'Recusada', description: 'O agente guarda a sua decisão.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível recusar', description: errorMessage(e) }),
  });
  if (!w) return null;
  const priceOk = Number(price) >= 9 && Number(price) <= 5000;
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-amber-400/40 bg-amber-400/5 p-3">
      <p className="text-sm text-fg">
        Esperando você: <span className="font-medium">{w.label}</span>
      </p>
      {w.reason ? <p className="text-xs text-muted">{w.reason}</p> : null}
      {w.kind === 'validar_produto' ? (
        <Field label="Preço (R$)" hint="Entre R$ 9 e R$ 5.000. Aprovar abre a validação com o vídeo e a lista de espera.">
          <Input type="number" min={9} max={5000} step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} className="max-w-40" />
        </Field>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" icon={Check} busy={approve.isPending} disabled={reject.isPending || (w.kind === 'validar_produto' && !priceOk)} onClick={() => approve.mutate()}>
          Aprovar
        </Button>
        <Button size="sm" variant="ghost" icon={X} busy={reject.isPending} disabled={approve.isPending} onClick={() => reject.mutate()}>
          Recusar
        </Button>
      </div>
    </div>
  );
};

const Validation: React.FC<{ launch: ProductLaunch; productId: string }> = ({ launch, productId }) => {
  const { toast } = useToast();
  const refresh = useRefresh(productId);
  const [signups, setSignups] = useState(String(launch.signups));
  const [clicks, setClicks] = useState(String(launch.clicks));
  const save = useMutation({
    mutationFn: () => agentApi.recordLaunch(launch.id, { signups: Number(signups) || 0, clicks: Number(clicks) || 0 }),
    onSuccess: (l) => {
      refresh();
      toast(l.status === 'passou' ? { tone: 'good', title: 'A validação passou', description: 'O agente propõe produzir; aprove aqui mesmo.' } : { title: 'Números anotados' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível salvar', description: errorMessage(e) }),
  });
  const labels: Record<ProductLaunch['status'], string> = { ativo: 'em andamento', passou: 'passou', nao_passou: 'não passou', encerrado: 'encerrada' };
  return (
    <Block title={`Validação (${labels[launch.status]})`}>
      <p>
        {launch.signups} de {launch.goal} inscritos na lista de espera · {launch.clicks} cliques · até {date(launch.ends_at)}
      </p>
      <ProgressBar value={launch.goal ? launch.signups / launch.goal : 0} label="Inscritos na lista de espera" className="my-1.5" />
      {launch.status === 'ativo' ? (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Inscritos">
            <Input type="number" min={0} value={signups} onChange={(e) => setSignups(e.target.value)} className="w-28" />
          </Field>
          <Field label="Cliques">
            <Input type="number" min={0} value={clicks} onChange={(e) => setClicks(e.target.value)} className="w-28" />
          </Field>
          <Button size="sm" variant="secondary" busy={save.isPending} onClick={() => save.mutate()}>
            Anotar
          </Button>
        </div>
      ) : null}
    </Block>
  );
};

const AssetCard: React.FC<{ a: ProductAsset; productId: string }> = ({ a, productId }) => {
  const { toast } = useToast();
  const refresh = useRefresh(productId);
  const { copied, copy } = useCopy();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(a.body);
  const decide = useMutation({
    mutationFn: (approve: boolean) => agentApi.decideAsset(a.id, approve),
    onSuccess: (x) => {
      refresh();
      toast({ tone: x.status === 'aprovado' ? 'good' : undefined, title: x.status === 'aprovado' ? 'Aprovada' : 'Descartada' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu', description: errorMessage(e) }),
  });
  const save = useMutation({
    mutationFn: () => agentApi.editAsset(a.id, { body: draft }),
    onSuccess: () => {
      refresh();
      setEditing(false);
      toast({ title: 'Texto salvo', description: 'Volta para rascunho: aprove de novo quando estiver bom.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível salvar', description: errorMessage(e) }),
  });
  const text = a.filled ?? a.body;
  return (
    <li className="flex flex-col gap-2 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={a.status === 'aprovado' ? 'good' : 'neutral'}>{a.status === 'aprovado' ? 'Aprovada' : 'Rascunho'}</Badge>
        <span className="text-xs text-subtle">{a.kind_label}</span>
        <span className="text-sm text-fg">{a.title}</span>
        {a.kind === 'email' && typeof a.data.quando === 'string' && a.data.quando ? <span className="text-xs text-subtle">({a.data.quando})</span> : null}
      </div>
      {a.kind === 'pagina' ? (
        <>
          {/* Sem allow-scripts nada roda no quadro (e a página já vem com CSP sem script); allow-same-origin só deixa o
              navegador desenhar a prévia, que alguns navegadores deixam em branco num quadro de origem opaca. */}
          <iframe title={`Prévia: ${a.title}`} src={productPageUrl(a.id)} sandbox="allow-same-origin" className="h-[420px] w-full rounded-md border border-line bg-white" />
          <div className="flex flex-wrap gap-3 text-xs">
            <a className="inline-flex items-center gap-1 text-accent hover:underline" href={productPageUrl(a.id)} target="_blank" rel="noreferrer">
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /> Abrir em outra aba
            </a>
            <a className="inline-flex items-center gap-1 text-accent hover:underline" href={productPageUrl(a.id, true)}>
              <Download className="h-3.5 w-3.5" aria-hidden="true" /> Baixar o HTML (para hospedar)
            </a>
          </div>
        </>
      ) : editing ? (
        <Textarea rows={8} value={draft} maxLength={20000} onChange={(e) => setDraft(e.target.value)} aria-label={`Texto de ${a.title}`} />
      ) : (
        <p className="whitespace-pre-wrap text-[13px] text-muted">{text}</p>
      )}
      <div className="flex flex-wrap gap-2">
        {editing ? (
          <>
            <Button size="sm" busy={save.isPending} disabled={!draft.trim()} onClick={() => save.mutate()}>
              Salvar
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancelar
            </Button>
          </>
        ) : (
          <>
            {a.status !== 'aprovado' && (a.kind === 'pagina' || a.kind === 'email') ? (
              <Button size="sm" icon={Check} busy={decide.isPending} onClick={() => decide.mutate(true)}>
                Aprovar
              </Button>
            ) : null}
            {a.kind !== 'pagina' ? (
              <>
                <Button size="sm" variant="secondary" icon={Copy} onClick={() => copy(a.id, text, 'Copiado')}>
                  {copied === a.id ? 'Copiado' : 'Copiar'}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  icon={Pencil}
                  onClick={() => {
                    setDraft(a.body);
                    setEditing(true);
                  }}
                >
                  Editar
                </Button>
              </>
            ) : null}
            {a.status !== 'aprovado' ? (
              <Button size="sm" variant="ghost" icon={X} busy={decide.isPending} onClick={() => decide.mutate(false)}>
                Descartar
              </Button>
            ) : null}
          </>
        )}
      </div>
    </li>
  );
};

const Platform: React.FC<{ p: InfoProduct }> = ({ p }) => {
  const { toast } = useToast();
  const refresh = useRefresh(p.id);
  const [platform, setPlatform] = useState(p.platform);
  const [checkout, setCheckout] = useState(p.checkout_url);
  const [waitlist, setWaitlist] = useState(p.waitlist_url);
  const save = useMutation({
    mutationFn: () => agentApi.setProductPlatform(p.id, { platform, checkout_url: checkout, waitlist_url: waitlist }),
    onSuccess: () => {
      refresh();
      toast({ tone: 'good', title: 'Links salvos' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível salvar', description: errorMessage(e) }),
  });
  return (
    <Block title="Plataforma e links">
      <p className="mb-2">Você cria a conta e o produto na plataforma que preferir (preço {p.price_label}, garantia de {p.guarantee_days} dias) e cola os links aqui. O agente nunca mexe em pagamento.</p>
      <div className="grid gap-2 sm:grid-cols-3">
        <Field label="Plataforma">
          <Input list="plataformas-de-venda" value={platform} maxLength={60} onChange={(e) => setPlatform(e.target.value)} />
        </Field>
        <Field label="Link do checkout">
          <Input value={checkout} placeholder="https://" maxLength={500} onChange={(e) => setCheckout(e.target.value)} />
        </Field>
        <Field label="Link da lista de espera">
          <Input value={waitlist} placeholder="https://" maxLength={500} onChange={(e) => setWaitlist(e.target.value)} />
        </Field>
      </div>
      <datalist id="plataformas-de-venda">
        {PLATFORMS.map((x) => (
          <option key={x} value={x} />
        ))}
      </datalist>
      <div className="mt-2">
        <Button size="sm" variant="secondary" busy={save.isPending} onClick={() => save.mutate()}>
          Salvar links
        </Button>
      </div>
    </Block>
  );
};

const Sales: React.FC<{ p: InfoProduct }> = ({ p }) => {
  const { toast } = useToast();
  const refresh = useRefresh(p.id);
  const file = useRef<HTMLInputElement>(null);
  const { copied, copy } = useCopy();
  const upload = useMutation({
    mutationFn: async (f: File) => agentApi.importSales(p.id, await f.text(), p.platform),
    onSuccess: (r) => {
      refresh();
      toast({ tone: 'good', title: 'Vendas importadas', description: `${r.novas} nova(s), ${r.atualizadas} atualizada(s), ${r.ignoradas} ignorada(s).` });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível importar', description: errorMessage(e) }),
  });
  const st = p.stats;
  return (
    <>
      <Block title="Vendas">
        {st ? (
          <p>
            {st.vendas} venda(s) · {brl(st.receita)} · {st.reembolsos} reembolso(s){st.reembolso_pct != null ? ` (${st.reembolso_pct}%)` : ''}
            {st.pendentes ? ` · ${st.pendentes} pendente(s)` : ''}
          </p>
        ) : null}
        {st?.por_origem.length ? (
          <table className="mt-2 w-full text-left text-xs">
            <thead className="text-subtle">
              <tr>
                <th className="py-1 font-medium">Origem</th>
                <th className="py-1 font-medium">Vendas</th>
                <th className="py-1 font-medium">Receita</th>
                <th className="py-1 font-medium">Conversão</th>
              </tr>
            </thead>
            <tbody>
              {st.por_origem.map((o) => (
                <tr key={o.source} className="border-t border-line">
                  <td className="py-1 text-fg">{o.video ?? o.source}</td>
                  <td className="py-1">{o.vendas}</td>
                  <td className="py-1">{brl(o.receita)}</td>
                  <td className="py-1">{o.conversao_pct != null ? `${o.conversao_pct}% de ${o.views?.toLocaleString('pt-BR')} views` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
        <p className="mt-2 text-xs text-subtle">Exporte as vendas da plataforma em CSV e importe aqui. O app lê só a transação, a data, o valor, o status e a origem (src): nome, e-mail e CPF de quem comprou ficam de fora.</p>
        <input
          ref={file}
          type="file"
          accept=".csv,text/csv"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) upload.mutate(f);
            e.target.value = '';
          }}
        />
        <div className="mt-2">
          <Button size="sm" variant="secondary" icon={FileUp} busy={upload.isPending} onClick={() => file.current?.click()}>
            Importar CSV de vendas
          </Button>
        </div>
      </Block>
      {p.links?.length ? (
        <Block title="Links por vídeo">
          <p className="mb-1 text-xs text-subtle">Cada vídeo com o próprio link (src = id do vídeo), para saber de onde vem cada venda. Se a sua plataforma usar outro nome (sck, utm_source), troque no link.</p>
          <ul className="flex flex-col gap-1">
            {p.links.map((l) => (
              <li key={l.youtube_id} className="flex flex-wrap items-center gap-2">
                <span className="text-fg">{l.title}</span>
                {l.url ? (
                  <button type="button" className="inline-flex items-center gap-1 text-xs text-accent hover:underline" onClick={() => copy(l.youtube_id, l.url!, 'Link copiado')}>
                    <Copy className="h-3 w-3" aria-hidden="true" /> {copied === l.youtube_id ? 'copiado' : 'copiar link'}
                  </button>
                ) : (
                  <span className="text-xs text-subtle">cole o link do checkout primeiro</span>
                )}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}
    </>
  );
};

const Detail: React.FC<{ id: string }> = ({ id }) => {
  const q = useQuery({
    queryKey: [...AGENT_PRODUCTS_KEY, id],
    queryFn: () => agentApi.product(id),
    refetchInterval: (query) => (query.state.data?.status === 'produzindo' && !query.state.data.assets?.length && !query.state.data.error ? 4000 : 30_000),
  });
  if (q.isLoading) return <Skeleton className="h-40" />;
  if (q.error || !q.data) return <ErrorBox error={q.error} title="Não foi possível abrir o produto" onRetry={() => q.refetch()} />;
  const p = q.data;
  const d = p.data;
  const validation = p.launches?.find((l) => l.kind === 'validacao');
  const assets = p.assets ?? [];
  return (
    <div className="flex flex-col gap-4 border-t border-line pt-3">
      {d.promessa ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Block title="Público e dor">
            <p>{d.publico}</p>
            <p className="mt-1">{d.dor}</p>
          </Block>
          <Block title="Promessa">
            <p className="text-fg">{d.promessa}</p>
            {d.por_que ? <p className="mt-1">{d.por_que}</p> : null}
          </Block>
          {d.conteudo?.length ? (
            <Block title="Conteúdo">
              <ul className="flex list-disc flex-col gap-0.5 pl-5">
                {d.conteudo.map((m, n) => (
                  <li key={n}>
                    <span className="text-fg">{m.titulo}</span>
                    {m.entrega ? `: ${m.entrega}` : ''}
                  </li>
                ))}
              </ul>
            </Block>
          ) : null}
          {d.validacao ? (
            <Block title="Plano de validação">
              Vídeo ({d.validacao.formato === 'long' ? 'longo' : 'Short'}): “{d.validacao.titulo_video}”. Chamada: {d.validacao.chamada} Meta: {d.validacao.meta_inscritos} inscritos em {d.validacao.dias} dias.
            </Block>
          ) : null}
          {d.riscos?.length ? (
            <Block title="Riscos">
              <ul className="flex list-disc flex-col gap-0.5 pl-5">
                {d.riscos.map((r, n) => (
                  <li key={n}>{r}</li>
                ))}
              </ul>
            </Block>
          ) : null}
        </div>
      ) : null}
      {validation ? <Validation launch={validation} productId={p.id} /> : null}
      {p.status === 'produzindo' && !assets.length && !p.error ? (
        <p className="flex items-center gap-2 text-sm text-muted">
          <Spinner /> O agente está escrevendo a página, os e-mails e a divulgação.
        </p>
      ) : null}
      {assets.length ? (
        <Block title="Peças de venda">
          <p className="mb-2 text-xs text-subtle">Aprove a página e os e-mails para o produto ficar pronto para cadastrar. Os e-mails são rascunhos para você mandar da sua ferramenta, só para quem se inscreveu.</p>
          <ul className="flex flex-col gap-2">
            {assets.map((a) => (
              <AssetCard key={a.id} a={a} productId={p.id} />
            ))}
          </ul>
        </Block>
      ) : null}
      {['validando', 'produzindo', 'pronto', 'a_venda', 'pausado'].includes(p.status) ? <Platform p={p} /> : null}
      {['pronto', 'a_venda', 'pausado'].includes(p.status) ? <Sales p={p} /> : null}
    </div>
  );
};

const ProductCard: React.FC<{ p: InfoProduct; channel: string }> = ({ p, channel }) => {
  const [open, setOpen] = useState(p.status !== 'descartado' && p.status !== 'falhou');
  return (
    <li className="flex flex-col gap-3 rounded-lg border border-line p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={STATUS_TONES[p.status]}>{p.status_label}</Badge>
        <span className="font-display text-[15px] text-fg">{p.name || p.theme || 'Produto novo'}</span>
        <span className="text-xs text-subtle">
          {channel}
          {p.format_label ? ` · ${p.format_label}` : ''}
          {p.price_brl != null ? ` · ${p.price_label}` : ''}
          {p.stats?.vendas ? ` · ${p.stats.vendas} venda(s), ${brl(p.stats.receita)}` : ''}
        </span>
        <span className="ml-auto text-xs text-subtle">{p.created_at ? formatRelative(p.created_at) : ''}</span>
        <button type="button" className="text-subtle hover:text-fg" aria-label={open ? 'Fechar o produto' : 'Abrir o produto'} onClick={() => setOpen((v) => !v)}>
          {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
        </button>
      </div>
      {p.status === 'gerando' ? (
        <p className="flex items-center gap-2 text-sm text-muted">
          <Spinner /> O agente está montando a hipótese (uma chamada ao Claude).
        </p>
      ) : null}
      {p.error ? <p className="text-sm text-red-300">{p.error}</p> : null}
      {p.status === 'descartado' && p.reason ? <p className="text-sm text-muted">Descartado: {p.reason}</p> : null}
      <Waiting p={p} />
      {open && p.status !== 'gerando' ? <Detail id={p.id} /> : null}
    </li>
  );
};

const AskProduct: React.FC<{ channels: Channel[] }> = ({ channels }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [channelId, setChannelId] = useState('');
  const [theme, setTheme] = useState('');
  const [note, setNote] = useState('');
  const cid = channelId || channels[0]?.id || '';
  const signals = useQuery({ queryKey: [...AGENT_PRODUCTS_KEY, 'sinais', cid], queryFn: () => agentApi.productSignals(cid), enabled: !!cid, staleTime: 60_000 });
  const start = useMutation({
    mutationFn: () => agentApi.startProduct(cid, theme.trim(), note.trim()),
    onSuccess: (p) => {
      setTheme('');
      setNote('');
      qc.invalidateQueries({ queryKey: AGENT_PRODUCTS_KEY });
      toast({ tone: 'good', title: p.status === 'gerando' ? 'O agente está montando a hipótese' : 'Já existe um produto com esse tema', description: 'Ela aparece aqui quando ficar pronta.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para pedir o produto', description: errorMessage(e) }),
  });
  const sig = signals.data;
  return (
    <Section title="Pedir um info produto" icon={Sparkles} description="O agente parte do que o público já pede (perguntas repetidas, vídeos que seguram a audiência) e monta a hipótese. Antes de produzir, ele valida com um vídeo e uma lista de espera.">
      {!channels.length ? (
        <p className="text-sm text-muted">Crie um canal primeiro: o produto nasce do público de um canal.</p>
      ) : (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (cid) start.mutate();
          }}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Canal">
              <Select value={cid} onChange={(e) => setChannelId(e.target.value)}>
                {channels.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Tema (opcional)" hint="Vazio: o agente escolhe pelos sinais de demanda.">
              <Input value={theme} maxLength={300} placeholder="Ex.: planilha de orçamento" onChange={(e) => setTheme(e.target.value)} />
            </Field>
          </div>
          {sig ? (
            <div className="rounded-lg border border-line p-3 text-[13px] text-muted">
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-subtle">Sinais de demanda</p>
              {sig.perguntas.length ? (
                <ul className="flex flex-col gap-1">
                  {sig.perguntas.map((t) => (
                    <li key={t.tema}>
                      <button type="button" className="text-accent hover:underline" onClick={() => setTheme(t.tema)}>
                        {t.tema}
                      </button>{' '}
                      ({t.vezes} perguntas): “{t.exemplos[0]}”
                    </li>
                  ))}
                </ul>
              ) : (
                <p>Nenhuma pergunta repetida nos comentários lidos ({sig.perguntas_lidas}). Leia os comentários do canal em Comentários para ter esse sinal.</p>
              )}
              {sig.retencao.length ? <p className="mt-1">Retenção mais alta: {sig.retencao.slice(0, 3).map((r) => `${r.titulo} (${Math.round(r.retencao_pct ?? 0)}%)`).join('; ')}</p> : null}
            </div>
          ) : null}
          <Field label="O que você tem em mente (opcional)">
            <Textarea value={note} rows={2} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div>
            <Button type="submit" icon={Sparkles} busy={start.isPending} disabled={!cid}>
              Pedir hipótese
            </Button>
          </div>
        </form>
      )}
    </Section>
  );
};

/** Info produtos (ADR 0006, fase 5): pedir, decidir, validar, aprovar as peças de venda e acompanhar as vendas. */
export const Products: React.FC = () => {
  const list = useQuery({
    queryKey: AGENT_PRODUCTS_KEY,
    queryFn: agentApi.products,
    refetchInterval: (q) => (q.state.data?.some((p) => p.status === 'gerando') ? 4000 : 60_000),
  });
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => api.get<Channel[]>('/api/channels') });
  const names = new Map((channels.data ?? []).map((c) => [c.id, c.name]));
  const rows = list.data ?? [];
  return (
    <div className="flex flex-col gap-6">
      <AskProduct channels={channels.data ?? []} />
      <Section title="Produtos" icon={Package} description="Preço, página, lançamento e descarte sempre esperam você. Garantia de 7 dias em todos; nada de promessa de ganho, depoimento ou escassez inventados.">
        {list.isLoading ? <Skeleton className="h-24" /> : null}
        <ErrorBox error={list.error} title="Não foi possível ler os produtos" onRetry={() => list.refetch()} />
        {list.data && !rows.length ? (
          <Empty title="Nenhum produto ainda">Peça acima ou na conversa ("quero um produto: ..."). Com comentários lidos, o agente também propõe quando vê uma pergunta que se repete.</Empty>
        ) : null}
        {rows.length ? (
          <ul className="flex flex-col gap-3">
            {rows.map((p) => (
              <ProductCard key={p.id} p={p} channel={names.get(p.channel_id ?? '') ?? ''} />
            ))}
          </ul>
        ) : null}
      </Section>
    </div>
  );
};
