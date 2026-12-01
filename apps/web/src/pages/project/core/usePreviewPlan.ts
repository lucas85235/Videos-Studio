// A conta do que falta gerar (GET /plan, com o cache): as imagens de IA e a narração do vídeo final.

import { useQuery } from '@tanstack/react-query';
import { api, type BuildPlan, type ProjectDetail } from '../../../api';
import { docJobRunning, freshness } from './model';

/**
 * Mesma chave em toda a página (a faixa "Próximo passo" e as cenas dão o mesmo número). A hora do último build entra na
 * chave: ele grava imagens sem criar versão nova do documento.
 */
export const usePreviewPlan = (detail: ProjectDetail, enabled = true) =>
  useQuery({
    queryKey: ['plan', detail.doc.id, 'preview', detail.project.current_version, freshness(detail).lastPreviewAt],
    queryFn: () => api.get<BuildPlan>(`/api/projects/${detail.doc.id}/plan?mode=preview`),
    enabled: enabled && Boolean(detail.style) && !docJobRunning(detail),
    retry: false,
    staleTime: 30_000,
  });

/** O que o vídeo final ainda vai gravar: os trechos de narração, com que voz e quantos créditos. */
export const useFinalPlan = (detail: ProjectDetail, enabled = true) =>
  useQuery({
    queryKey: ['plan', detail.doc.id, 'final', detail.project.current_version],
    queryFn: () => api.get<BuildPlan>(`/api/projects/${detail.doc.id}/plan?mode=final`),
    enabled: enabled && Boolean(detail.style) && !docJobRunning(detail),
    retry: false,
    staleTime: 30_000,
  });
