import { deleteRequest, getJson, postJson, putBinary, putJson } from './client'
import type {
  PlanCreate,
  PlanDetail,
  PlanDraftArtifact,
  PlanDraftUpdate,
  PlanDuplicateRequest,
  PlanImageWritten,
  PlanListResponse,
  ProgressionModelCatalogResponse,
} from './plan-types'
import type { PlanAnalysisRequest, PlanAnalysisResult } from './plan-analysis-types'
import type {
  PlanAIExportResult,
  PlanAIImportDocument,
  PlanExportRequest,
} from './plan-export-types'

export const plansApi = {
  list: (signal?: AbortSignal) => getJson<PlanListResponse>('/api/plans', undefined, signal),
  progressionModels: (signal?: AbortSignal) =>
    getJson<ProgressionModelCatalogResponse>(
      '/api/plans/catalog/progression-models',
      undefined,
      signal,
    ),
  create: (payload: PlanCreate, signal?: AbortSignal) =>
    postJson<PlanDraftArtifact>('/api/plans', payload, signal),
  importPlan: (payload: PlanAIImportDocument, signal?: AbortSignal) =>
    postJson<PlanDraftArtifact>('/api/plans/import', payload, signal),
  /** Without a body (`{}`) the backend copies the draft and names it "<name> copy" (`04` §4). */
  duplicate: (planId: number, body: PlanDuplicateRequest = {}, signal?: AbortSignal) =>
    postJson<PlanDraftArtifact>(`/api/plans/${planId}/duplicate`, body, signal),
  detail: (planId: number, signal?: AbortSignal) =>
    getJson<PlanDetail>(`/api/plans/${planId}`, undefined, signal),
  uploadImage: (planId: number, image: Blob, signal?: AbortSignal) =>
    putBinary<PlanImageWritten>(`/api/plans/${planId}/image`, image, signal),
  deleteImage: (planId: number, signal?: AbortSignal) =>
    deleteRequest(`/api/plans/${planId}/image`, signal),
  draft: (planId: number, signal?: AbortSignal) =>
    getJson<PlanDraftArtifact>(`/api/plans/${planId}/draft`, undefined, signal),
  saveDraft: (planId: number, payload: PlanDraftUpdate, signal?: AbortSignal) =>
    putJson<PlanDraftArtifact>(`/api/plans/${planId}/draft`, payload, signal),
  analyzeDraft: (planId: number, payload: PlanAnalysisRequest, signal?: AbortSignal) =>
    postJson<PlanAnalysisResult>(`/api/plans/${planId}/draft/analysis`, payload, signal),
  exportDraft: (planId: number, payload: PlanExportRequest, signal?: AbortSignal) =>
    postJson<PlanAIExportResult>(`/api/plans/${planId}/draft/export`, payload, signal),
  delete: (planId: number, signal?: AbortSignal) =>
    deleteRequest(`/api/plans/${planId}`, signal),
}
