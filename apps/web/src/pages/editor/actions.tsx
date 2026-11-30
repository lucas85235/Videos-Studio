/* As edições da Timeline, num lugar só: arrastar, botões, atalhos e o painel de detalhes chamam as mesmas funções. */
import type { FxType } from '@vstudio/renderer';
import { useMemo } from 'react';
import { type BackgroundOverride } from '../../api';
import { backgroundApi } from '../../apiBackground';
import { type EditorScene, editorApi, type EditorView, type EditResult, type MaterialPick, type TextKey } from '../../apiEditor';
import type { MediaPayload } from './drag';
import { CARD_KINDS, coverOf, findFx, findShot, fxLabel, fxTitle, Moved, plural, sceneAt, type Selection, splitWord, TEXT_LABEL, type Word, wordNow } from './model';
import { type Editor, type Notice, useEditor } from './state';
import { useSwapDialog } from './SwapDialog';

export type DropTarget = { track: string; t: number; word: Word | null; scene: EditorScene | null; shot: number | null };

/** A cena, como está agora (o que a tela guardou pode ser de antes da última edição). */
const now = (ed: Editor, id: string) => ed.view.scenes.find((s) => s.id === id) ?? null;

const selectFx = (r: EditResult): Selection => (r.fx === null ? null : { type: 'fx', scene: r.scene_id, i: r.fx });

export const useActions = () => {
  const ed = useEditor();
  const ask = useSwapDialog();
  return useMemo(() => {
    const { projectId, notify } = ed;
    /** O efeito que o usuário pegou, como pedido ao servidor. A posição dele na lista é achada na hora em que a edição
     * roda: as que estavam na fila podem tê-la mudado. */
    const fxTarget = (sceneId: string, i: number) => {
      const scene = now(ed, sceneId);
      const fx = scene?.fx.find((f) => f.i === i);
      return (view: EditorView) => {
        const found = scene && fx ? findFx(view, scene, fx) : null;
        if (!found) throw new Moved();
        return { scene_id: found.scene.id, index: found.fx.i, expect: { type: found.fx.type, at: found.fx.at } };
      };
    };
    /** O plano que o usuário pegou, do mesmo jeito. */
    const shotTarget = (sceneId: string, i: number) => {
      const shot = now(ed, sceneId)?.shots.find((s) => s.i === i);
      return (view: EditorView) => {
        const scene = view.scenes.find((s) => s.id === sceneId);
        const found = scene && shot ? findShot(scene, shot) : null;
        if (!found) throw new Moved();
        return { scene_id: sceneId, index: found.i, expect: { at: found.at } };
      };
    };
    const pickOf = (p: MediaPayload): MaterialPick | null =>
      p.kind === 'pool' ? { via: 'pool', pool_id: p.id } : p.kind === 'video' ? { via: 'video', video: p.path } : null;

    const material = (scene: EditorScene, pick: MaterialPick, opts: { place?: 'replace' | 'background'; shot?: number } = {}, done: Notice | null = null) => {
      // Cortar o trecho (ou baixar o item) leva alguns segundos: a tela avisa que está trabalhando.
      if (pick.via !== 'none') notify({ title: pick.via === 'video' ? `Cortando o trecho para a cena ${scene.n}…` : `Pondo na cena ${scene.n}…`, ms: 60_000 });
      const shot = opts.shot !== undefined ? shotTarget(scene.id, opts.shot) : null;
      return ed.edit(
        (base, view) => {
          const at = shot?.(view);
          return editorApi.material(projectId, { ...base, scene_id: scene.id, pick, place: opts.place, ...(at ? { shot: at.index, expect: at.expect } : {}) });
        },
        {
          after: () => ({ type: 'scene', id: scene.id, ...(opts.shot !== undefined ? { shot: opts.shot } : {}) }),
          done: () => {
            notify(null); // tira o "Cortando…"
            return done ?? undefined;
          },
        },
      );
    };

    const actions = {
      /** O começo da cena passa para a palavra. */
      cut: (scene: EditorScene, word: Word) =>
        ed.edit((base, view) => editorApi.cut(projectId, { ...base, scene_id: scene.id, word: wordNow(view, word).i })),
      /** Divide a cena do cursor na palavra mais perto dele. */
      split: () => {
        const scene = sceneAt(ed.view, ed.clock.t);
        const word = scene ? splitWord(ed.ix, scene, ed.clock.t) : null;
        if (!scene || !word) {
          notify({ tone: 'info', title: 'Não dá para dividir aqui', description: 'A cena precisa de pelo menos duas palavras faladas.' });
          return;
        }
        if (scene.locked) {
          notify({ tone: 'info', title: `A cena ${scene.n} está travada`, description: 'Destrave nos detalhes para dividir.' });
          return;
        }
        void ed.edit(
          (base, view) => {
            const at = wordNow(view, word);
            return editorApi.split(projectId, { ...base, scene_id: at.scene, word: at.i });
          },
          { after: (r) => ({ type: 'scene', id: r.scene_id }), done: () => ({ tone: 'good', title: `Cena ${scene.n} dividida em “${word.text}”`, undo: true }) },
        );
      },
      removeScene: (scene: EditorScene) => {
        const cover = coverOf(ed.view, scene);
        if (!cover) {
          notify({ tone: 'info', title: 'Não dá para apagar esta cena', description: 'É a única deste trecho da fala: troque o material dela em vez de apagar.', ms: 7000 });
          return;
        }
        void ed.edit((base) => editorApi.remove(projectId, { ...base, scene_id: scene.id }), {
          after: (r) => ({ type: 'scene', id: r.scene_id }),
          done: () => ({ tone: 'good', title: `Cena ${scene.n} apagada`, description: `A cena ${cover.n} agora cobre a fala dela.`, undo: true }),
        });
      },
      removeFx: (sceneId: string, i: number) => {
        const fx = now(ed, sceneId)?.fx.find((f) => f.i === i);
        if (!fx) return;
        const target = fxTarget(sceneId, i);
        void ed.edit((base, view) => editorApi.fx(projectId, { ...base, ...target(view), off: true }), {
          after: () => null,
          done: () => ({ tone: 'good', title: `Apagado: ${fxLabel(fx.type).toLowerCase()}`, description: fxTitle(fx) === fxLabel(fx.type) ? undefined : fxTitle(fx), undo: true }),
        });
      },
      patchFx: (sceneId: string, i: number, patch: { dur_ms?: number; params?: Record<string, unknown>; locked?: boolean }) => {
        const target = fxTarget(sceneId, i);
        return ed.edit((base, view) => editorApi.fx(projectId, { ...base, ...target(view), ...patch }));
      },
      /** Leva o efeito para outra palavra, na mesma cena ou em outra. */
      moveFx: (sceneId: string, i: number, word: Word) => {
        const target = fxTarget(sceneId, i);
        return ed.edit(
          (base, view) => {
            const to = wordNow(view, word);
            return editorApi.fxMove(projectId, { ...base, ...target(view), to_scene_id: to.scene, at: to.at });
          },
          { after: selectFx },
        );
      },
      addFx: (type: FxType, word: Word, params?: Record<string, unknown>) =>
        ed.edit(
          (base, view) => {
            const at = wordNow(view, word);
            return editorApi.fxAdd(projectId, { ...base, scene_id: at.scene, type, at: at.at, params });
          },
          { after: selectFx },
        ),
      addMeme: (id: string, title: string, word: Word) =>
        ed.edit(
          (base, view) => {
            const at = wordNow(view, word);
            return editorApi.meme(projectId, { ...base, scene_id: at.scene, at: at.at, lib_id: id });
          },
          {
            after: selectFx,
            done: () => {
              ed.clock.seek(word.t + 0.12);
              return { tone: 'good', title: `“${title}” entra em “${word.text}”`, undo: true };
            },
          },
        ),
      setText: (scene: EditorScene, key: TextKey, text: string) =>
        ed.edit((base) => editorApi.texts(projectId, { ...base, scene_id: scene.id, texts: { [key]: text } })),
      removeText: (scene: EditorScene, key: TextKey) => {
        void ed.edit((base) => editorApi.texts(projectId, { ...base, scene_id: scene.id, texts: { [key]: '' } }), {
          after: () => ({ type: 'scene', id: scene.id }),
          done: () => ({ tone: 'good', title: `Apagado: ${TEXT_LABEL[key].toLowerCase()}`, undo: true }),
        });
      },
      patchShot: (sceneId: string, index: number, { word, ...patch }: { remove?: boolean; word?: Word; pool_id?: string; locked?: boolean }) => {
        const target = shotTarget(sceneId, index);
        return ed.edit(
          (base, view) => {
            const at = word ? wordNow(view, word) : null;
            if (at && at.scene !== sceneId) throw new Moved(); // o corte passou por cima da palavra: ela é de outra cena
            return editorApi.shot(projectId, { ...base, ...target(view), ...patch, ...(at ? { at: at.at } : {}) });
          },
          { after: () => ({ type: 'scene', id: sceneId, ...(patch.remove ? {} : { shot: index }) }) },
        );
      },
      material,
      /** Põe um item da biblioteca na cena. Cartão e cena com vários planos perguntam onde. */
      swap: async (scene: EditorScene, payload: MediaPayload, shot: number | null) => {
        const pick = pickOf(payload);
        if (!pick) return;
        if (scene.locked) {
          notify({ tone: 'info', title: `A cena ${scene.n} está travada`, description: 'Destrave nos detalhes para trocar o material.' });
          return;
        }
        const card = CARD_KINDS.has(scene.kind);
        const shots = ed.ix.shots.get(scene.id) ?? [];
        const choice = card || (shots.length > 1 && shot !== null) ? await ask({ scene, title: payload.title, card, shot, shots: shots.length }) : 'replace';
        if (!choice) return;
        const ok = await material(scene, pick, choice === 'shot' && shot !== null ? { shot } : { place: choice === 'background' ? 'background' : 'replace' }, {
          tone: 'good',
          title: `Cena ${scene.n} agora mostra “${payload.title}”`,
          undo: true,
        });
        if (ok && (ed.clock.t < scene.t || ed.clock.t >= scene.t + scene.dur)) ed.clock.seek(scene.t + 0.05);
      },
      setBackground: (patch: Partial<BackgroundOverride>) => {
        const { background: bg, background_own: own } = ed.view;
        const override: BackgroundOverride = {
          mode: patch.mode ?? own.mode ?? bg?.mode ?? 'all',
          files: patch.files ?? own.files,
          dim: patch.dim !== undefined ? patch.dim : own.dim,
        };
        return ed.other(() => backgroundApi.save(projectId, override));
      },
      dropBackground: async (payload: MediaPayload) => {
        if (payload.kind !== 'video') {
          notify({ tone: 'info', title: 'Só vídeo seu vai para o fundo', description: 'Arraste da aba Meus vídeos.' });
          return;
        }
        // Vídeo no fundo de um vídeo com imagens: atrás dos textos. Sem imagens, no vídeo todo.
        const cards = ed.view.scenes.filter((s) => CARD_KINDS.has(s.kind) && !s.src).length;
        const mode = ed.view.background?.mode && ed.view.background.mode !== 'off' ? ed.view.background.mode : cards ? 'cards' : 'all';
        const ok = await ed.other(() => backgroundApi.save(projectId, { mode, files: [payload.path], dim: ed.view.background?.dim ?? null }));
        if (!ok) return;
        ed.select({ type: 'background' }, { seek: false });
        notify({
          tone: 'good',
          title: `“${payload.title}” no fundo`,
          description: mode === 'cards' ? `Toca atrás dos cartões (${plural(cards, 'cena', 'cenas')}). Nos detalhes dá para pôr no vídeo todo.` : 'Toca no vídeo todo, no lugar das imagens.',
          undo: true,
          ms: 7000,
        });
      },
      drop: (payload: MediaPayload, target: DropTarget) => {
        if (payload.kind === 'meme') {
          if (target.word) void actions.addMeme(payload.id, payload.title, target.word);
        } else if (payload.kind === 'sound') {
          if (target.word) void actions.addFx('sfx', target.word, payload.lib ? { kind: 'pop', lib_id: payload.id } : { kind: payload.id });
        } else if (target.track === 'bg') void actions.dropBackground(payload);
        else if (target.scene) void actions.swap(target.scene, payload, target.shot);
      },
      /** Apaga o que está selecionado. */
      removeSelected: () => {
        const { sel } = ed;
        if (!sel) return;
        if (sel.type === 'fx') actions.removeFx(sel.scene, sel.i);
        else if (sel.type === 'text') {
          const scene = now(ed, sel.scene);
          if (scene) actions.removeText(scene, sel.key);
        } else if (sel.type === 'background') void actions.setBackground({ mode: 'off' }).then((ok) => ok && ed.select(null));
        else if (sel.type === 'scene') {
          const scene = now(ed, sel.id);
          if (!scene) return;
          if (sel.shot !== undefined && scene.shots.length > 1) void actions.patchShot(scene.id, sel.shot, { remove: true });
          else actions.removeScene(scene);
        }
      },
    };
    return actions;
  }, [ask, ed]);
};

export type Actions = ReturnType<typeof useActions>;

/** O que o botão Apagar faz com a seleção de agora; null: nada para apagar. */
export const removeLabel = (ed: Editor): string | null => {
  const { sel } = ed;
  if (!sel) return null;
  if (sel.type === 'fx') return 'Apagar este efeito (Del)';
  if (sel.type === 'text') return 'Apagar este texto (Del)';
  if (sel.type === 'background') return 'Tirar o vídeo de fundo (Del)';
  if (sel.type === 'scene') return sel.shot !== undefined ? 'Apagar este plano (Del)' : 'Apagar a cena: a vizinha cobre a fala (Del)';
  return null;
};
