import { FormEvent, createContext, useContext, useEffect, useMemo, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import { Activity, Bot, Cable, Camera, Clapperboard, Cpu, Radio, ScanSearch } from 'lucide-react'

type CameraRuntimeConfig = {
  camera_type?: string | null
  camera_name?: string | null
  camera_index_or_path?: string | null
  camera_width?: number | null
  camera_height?: number | null
  camera_fps?: number | null
  camera_max_age_ms?: number | null
}

type CameraCandidate = {
  device: string
  label?: string
  nodes?: string[]
  node_count?: number
  assigned_roles: string[]
}

type SystemStatus = {
  is_orin?: boolean
  project_root: string
  env_path: string
  data_root: string
  output_root: string
  python_version: string
  cuda_available: boolean
  gpu_name?: string | null
  runtime_env_file: string
  tty_devices: string[]
  video_devices: string[]
  leader_port?: string | null
  follower_port?: string | null
  camera_type?: string | null
  camera_name?: string | null
  camera_index_or_path?: string | null
  camera_width?: number | null
  camera_height?: number | null
  camera_fps?: number | null
  wrist_camera?: CameraRuntimeConfig | null
  external_camera?: CameraRuntimeConfig | null
}

type JobSummary = {
  id: string
  kind: string
  title: string
  status: string
  started_at: string
  ended_at?: string | null
  exit_code?: number | null
  log_path: string
}

type JobDetail = JobSummary & {
  logs: string[]
}

type TaskClassRecord = {
  id: string
  name: string
  slug: string
  description: string
  created_at: string
}

type VisionCategory = 'wrist' | 'external' | 'dual' | 'state_only'

type DatasetVersion = {
  id: string
  task_class: string
  repo_id: string
  local_path: string
  task_label: string
  episode_count: number
  notes: string
  created_at: string
  has_images: boolean
  image_keys: string[]
  vision_category: VisionCategory
  vision_label: string
  has_state: boolean
  has_env_state: boolean
  train_mode: 'wrist_rgb_act' | 'state_only_act' | 'unsupported'
  train_label: string
  rename_map: Record<string, string>
}

type RecordControlState = {
  job_id: string
  phase: string
  current_episode: number
  num_episodes: number
  recorded_episodes: number
  dataset_repo_id: string
  record_mode: string
  message: string
  job_status: string
}

type CameraPreviewStatus = {
  source?: string
  teleop_active?: boolean
  teleop_primary_role?: string
  teleop_roles?: string[]
  execute_active?: boolean
  execute_run_mode?: string
  execute_primary_role?: string
  execute_roles?: string[]
  record_active?: boolean
  record_mode?: string
  record_primary_role?: string
  record_roles?: string[]
}

type CurrentDevicesResponse = {
  runtime_env_file: string
  runtime_config: Partial<SystemStatus> & {
    wrist_camera?: CameraRuntimeConfig | null
    external_camera?: CameraRuntimeConfig | null
  }
}

type ModelVersion = {
  id: string
  task_class: string
  policy_repo_id: string
  output_dir: string
  policy_path: string
  status: string
  pinned: boolean
  created_at: string
  has_images: boolean
  image_keys: string[]
  vision_category: VisionCategory
  vision_label: string
  has_state: boolean
  has_env_state: boolean
  policy_type: string
  run_mode: 'wrist_rgb_rollout' | 'external_rgb_rollout' | 'state_only_rollout' | 'unsupported'
  run_label: string
  recommended_execute_fps?: number | null
  rename_map: Record<string, string>
}

type ResourceKey = 'serial' | 'train'
type DeviceProfileId = 'xr_so101'
type DeviceLayoutVariant = 'console_standard' | 'console_compact'
type DeviceProfile = {
  id: DeviceProfileId
  label: string
  consoleName: string
  consoleTitle: string
  description: string
  extensionNote: string
  layoutVariant: DeviceLayoutVariant
}

const visionCategoryConfigs = [
  { key: 'wrist' as VisionCategory, title: '腕部摄像头' },
  { key: 'external' as VisionCategory, title: '外部摄像头' },
  { key: 'dual' as VisionCategory, title: '双摄像头' },
]

const navItems = [
  { to: '/', label: '设备', icon: ScanSearch },
  { to: '/teleop', label: '遥操作', icon: Cable },
  { to: '/record', label: '录制', icon: Clapperboard },
  { to: '/train', label: '训练', icon: Radio },
  { to: '/tasks', label: '模型', icon: Bot },
]

const jobResourceGroups: Record<string, ResourceKey[]> = {
  teleop: ['serial'],
  record: ['serial'],
  calibrate: ['serial'],
  train: ['train'],
  execute: ['serial'],
}

const jobRouteMap: Record<string, string> = {
  teleop: '/teleop',
  record: '/record',
  train: '/train',
  execute: '/tasks',
}

const deviceProfileStorageKey = 'xr-workflow:device-profile'
const legacyDeviceProfileIdMap: Record<string, DeviceProfileId> = {
  so101_xr: 'xr_so101',
}
const deviceProfiles: DeviceProfile[] = [
  {
    id: 'xr_so101',
    label: 'XR SO101',
    consoleName: 'XR SO101 Console',
    consoleTitle: 'Console',
    description: '面向 XR SO101 的工业风机器人控制台。',
    extensionNote: '后续型号在此扩展。',
    layoutVariant: 'console_standard',
  },
]
const defaultDeviceProfileId: DeviceProfileId = 'xr_so101'

const sessionJobIdsByKind: Record<string, string> = {}
const projectDisplayRoot = '/home/xrobot/xrarm/lerobot'
const defaultProductDataRoot = `${projectDisplayRoot}/data/${defaultDeviceProfileId}`
const defaultProductOutputRoot = `${projectDisplayRoot}/outputs/${defaultDeviceProfileId}`
const recordFormStorageKey = 'xr-workflow:record-form'
const systemStatusCacheStorageKey = 'xr-workflow:system-status-cache'
const defaultRecordForm = {
  task_class: 'pick_and_place',
  dataset_name: '',
  num_episodes: 30,
  episode_time_s: 0,
  fps: 15,
  force_camera_fps: false,
}

type DeviceProfileContextValue = {
  profileId: DeviceProfileId
  profile: DeviceProfile
  setProfileId: (profileId: DeviceProfileId) => void
}

const DeviceProfileContext = createContext<DeviceProfileContextValue | null>(null)

function resolveDeviceProfile(profileId?: string | null) {
  const normalizedId = (profileId && legacyDeviceProfileIdMap[profileId]) || profileId
  return deviceProfiles.find((item) => item.id === normalizedId) || deviceProfiles[0]
}

function loadDeviceProfileId(): DeviceProfileId {
  if (typeof window === 'undefined') return defaultDeviceProfileId
  try {
    const raw = window.localStorage.getItem(deviceProfileStorageKey)
    return resolveDeviceProfile(raw).id
  } catch {
    return defaultDeviceProfileId
  }
}

function useDeviceProfile() {
  const context = useContext(DeviceProfileContext)
  if (!context) {
    const fallback = resolveDeviceProfile(defaultDeviceProfileId)
    return {
      profileId: fallback.id,
      profile: fallback,
      setProfileId: () => undefined,
    }
  }
  return context
}

function workspacePrimaryGridClasses(layoutVariant: DeviceLayoutVariant) {
  if (layoutVariant === 'console_compact') {
    return 'grid items-stretch gap-5 lg:min-h-0 lg:flex-[2] lg:grid-cols-[minmax(0,1fr)_minmax(360px,1fr)]'
  }
  return 'grid items-stretch gap-6 lg:min-h-0 lg:flex-[2] lg:grid-cols-[minmax(0,1.04fr)_minmax(360px,0.96fr)]'
}

function workspacePreviewGridClasses(layoutVariant: DeviceLayoutVariant) {
  if (layoutVariant === 'console_compact') {
    return 'grid gap-4 lg:grid-cols-2'
  }
  return 'grid gap-4 xl:grid-cols-2'
}

function deviceStatusLayoutClasses(layoutVariant: DeviceLayoutVariant) {
  if (layoutVariant === 'console_compact') {
    return {
      primaryGrid: workspacePrimaryGridClasses(layoutVariant),
      bottomGrid: 'grid items-stretch gap-5 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.08fr)_minmax(320px,0.92fr)]',
      leftMetrics: 'grid gap-3 md:grid-cols-2 2xl:grid-cols-4',
      rightSummary: 'grid gap-3 sm:grid-cols-2 2xl:grid-cols-4',
      previewGrid: workspacePreviewGridClasses(layoutVariant),
    }
  }
  return {
    primaryGrid: workspacePrimaryGridClasses(layoutVariant),
    bottomGrid: 'grid items-stretch gap-6 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.15fr)_minmax(320px,0.85fr)]',
    leftMetrics: 'grid gap-3 xl:grid-cols-4',
    rightSummary: 'grid gap-3 sm:grid-cols-2 xl:grid-cols-4',
    previewGrid: workspacePreviewGridClasses(layoutVariant),
  }
}

function teleopLayoutClasses(layoutVariant: DeviceLayoutVariant) {
  if (layoutVariant === 'console_compact') {
    return {
      primaryGrid: workspacePrimaryGridClasses(layoutVariant),
      statusGrid: 'grid gap-3 md:grid-cols-3',
      workspaceStatusGrid: 'grid gap-3 sm:grid-cols-2 xl:grid-cols-4',
      previewGrid: workspacePreviewGridClasses(layoutVariant),
      bottomGrid: 'grid items-stretch gap-5 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.08fr)_minmax(320px,0.92fr)]',
    }
  }
  return {
    primaryGrid: workspacePrimaryGridClasses(layoutVariant),
    statusGrid: 'grid gap-3 xl:grid-cols-3',
    workspaceStatusGrid: 'grid gap-3 sm:grid-cols-2 xl:grid-cols-4',
    previewGrid: workspacePreviewGridClasses(layoutVariant),
    bottomGrid: 'grid items-stretch gap-6 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.02fr)_minmax(360px,0.98fr)]',
  }
}

function DeviceProfileProvider({ children }: { children: React.ReactNode }) {
  const [profileId, setProfileId] = useState<DeviceProfileId>(loadDeviceProfileId)
  const profile = useMemo(() => resolveDeviceProfile(profileId), [profileId])

  useEffect(() => {
    if (typeof window === 'undefined') return
    window.localStorage.setItem(deviceProfileStorageKey, profileId)
  }, [profileId])

  useEffect(() => {
    if (typeof window === 'undefined') return
    window.document.title = profile.consoleName
  }, [profile.consoleName])

  return <DeviceProfileContext.Provider value={{ profileId, profile, setProfileId }}>{children}</DeviceProfileContext.Provider>
}

function loadRecordForm() {
  if (typeof window === 'undefined') return defaultRecordForm
  try {
    const raw = window.localStorage.getItem(recordFormStorageKey)
    if (!raw) return defaultRecordForm
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return defaultRecordForm
    return {
      ...defaultRecordForm,
      ...parsed,
    }
  } catch {
    return defaultRecordForm
  }
}

function formatApiErrorText(raw: string, fallbackStatus?: number) {
  if (!raw) return fallbackStatus ? `Request failed: ${fallbackStatus}` : 'Request failed'
  try {
    const parsed = JSON.parse(raw) as {
      detail?: string | { message?: string; raw_output?: string }
      message?: string
      raw_output?: string
    }
    if (typeof parsed.detail === 'string' && parsed.detail) return parsed.detail
    if (parsed.detail && typeof parsed.detail === 'object') {
      if (parsed.detail.raw_output) return parsed.detail.raw_output
      if (parsed.detail.message) return parsed.detail.message
    }
    if (parsed.raw_output) return parsed.raw_output
    if (parsed.message) return parsed.message
  } catch {
    // Fall back to the raw response body when it is not JSON.
  }
  return raw
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!response.ok) {
    throw new Error(formatApiErrorText(await response.text(), response.status))
  }
  return response.json() as Promise<T>
}

function usePolling<T>(loader: () => Promise<T>, deps: unknown[] = [], intervalMs = 5000) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string>('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let active = true
    const run = async () => {
      try {
        const result = await loader()
        if (!active) return
        setData(result)
        setError('')
      } catch (err) {
        if (!active) return
        setError(err instanceof Error ? err.message : String(err))
      } finally {
        if (active) setLoading(false)
      }
    }
    void run()
    const timer = window.setInterval(run, intervalMs)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, deps)

  return { data, error, loading, refresh: async () => setData(await loader()) }
}

function readCachedSystemStatus(): SystemStatus | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(systemStatusCacheStorageKey)
    if (!raw) return null
    return JSON.parse(raw) as SystemStatus
  } catch {
    return null
  }
}

function writeCachedSystemStatus(status: SystemStatus) {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.setItem(systemStatusCacheStorageKey, JSON.stringify(status))
  } catch {
    // Ignore cache persistence errors.
  }
}

function mergeRuntimeConfigIntoStatus(
  runtimeConfig?: CurrentDevicesResponse['runtime_config'] | null,
  seed?: SystemStatus | null,
): SystemStatus | null {
  if (!runtimeConfig && !seed) return null
  const base = seed || {
    project_root: projectDisplayRoot,
    env_path: '',
    data_root: defaultProductDataRoot,
    output_root: defaultProductOutputRoot,
    python_version: '--',
    cuda_available: false,
    gpu_name: null,
    runtime_env_file: '',
    tty_devices: [],
    video_devices: [],
    leader_port: null,
    follower_port: null,
    camera_type: 'none',
    camera_name: 'none',
    camera_index_or_path: null,
    camera_width: null,
    camera_height: null,
    camera_fps: null,
    wrist_camera: { camera_type: 'none', camera_name: 'wrist', camera_index_or_path: null },
    external_camera: { camera_type: 'none', camera_name: 'external', camera_index_or_path: null },
  }
  if (!runtimeConfig) return base
  const merged = {
    ...base,
    ...runtimeConfig,
    wrist_camera: {
      ...(base.wrist_camera || {}),
      ...(runtimeConfig.wrist_camera || {}),
    },
    external_camera: {
      ...(base.external_camera || {}),
      ...(runtimeConfig.external_camera || {}),
    },
  } as SystemStatus
  const preferredCamera = merged.wrist_camera?.camera_type !== 'none' ? merged.wrist_camera : merged.external_camera
  if (preferredCamera?.camera_index_or_path) {
    merged.camera_type = preferredCamera.camera_type || merged.camera_type
    merged.camera_name = preferredCamera.camera_name || merged.camera_name
    merged.camera_index_or_path = preferredCamera.camera_index_or_path || merged.camera_index_or_path
    merged.camera_width = preferredCamera.camera_width ?? merged.camera_width
    merged.camera_height = preferredCamera.camera_height ?? merged.camera_height
    merged.camera_fps = preferredCamera.camera_fps ?? merged.camera_fps
  }
  return merged
}

function useSystemStatus(intervalMs = 5000) {
  const [bootstrapStatus, setBootstrapStatus] = useState<SystemStatus | null>(() => readCachedSystemStatus())
  const polling = usePolling<SystemStatus>(() => request('/api/system/status'), [], intervalMs)

  useEffect(() => {
    let active = true
    void request<CurrentDevicesResponse>('/api/devices/current')
      .then((result) => {
        if (!active) return
        setBootstrapStatus((current) => mergeRuntimeConfigIntoStatus(result.runtime_config, current))
      })
      .catch(() => {
        // Ignore bootstrap failures and wait for the full status polling result.
      })
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    if (!polling.data) return
    writeCachedSystemStatus(polling.data)
    setBootstrapStatus(polling.data)
  }, [polling.data])

  return {
    ...polling,
    data: polling.data || bootstrapStatus,
    loading: polling.loading && !bootstrapStatus,
  }
}

function formatDate(value?: string | null) {
  if (!value) return '--'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function formatSidebarDate(value?: string | null) {
  if (!value) return '--'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

function statusLabel(status: string) {
  return ({ running: '运行中', stopping: '停止中', succeeded: '成功', failed: '失败', stopped: '已停止', connecting: '连接中', closed: '已关闭' } as Record<string, string>)[status] || status
}

function resourceLabel(resource: ResourceKey) {
  return ({ serial: '机械臂串口', train: '训练资源' } as Record<ResourceKey, string>)[resource]
}

function jobResources(kind: string) {
  return jobResourceGroups[kind] || []
}

function resourceText(resources: ResourceKey[]) {
  if (!resources.length) return '当前资源'
  return Array.from(new Set(resources)).map(resourceLabel).join('、')
}

function isActiveJob(job: JobSummary) {
  return ['running', 'stopping'].includes(job.status)
}

function activeJobs(jobs?: JobSummary[] | null) {
  return (jobs || []).filter(isActiveJob)
}

function conflictsForResources(resources: ResourceKey[], jobs?: JobSummary[] | null) {
  return activeJobs(jobs).filter((job) => jobResources(job.kind).some((resource) => resources.includes(resource)))
}

function formatConflictReason(resources: ResourceKey[], blockers: JobSummary[]) {
  if (!blockers.length) return ''
  const titles = blockers.map((job) => job.title).join('、')
  return `当前不可启动：${titles} 正在运行，占用${resourceText(resources)}。`
}

function blockersExcludingKinds(blockers: JobSummary[], excludedKinds: string[]) {
  if (!excludedKinds.length) return blockers
  return blockers.filter((job) => !excludedKinds.includes(job.kind))
}

function routeForJob(kind: string) {
  return jobRouteMap[kind] || '/'
}

function latestJobOfKind(jobs: JobSummary[] | undefined, kind: string) {
  return jobs?.find((item) => item.kind === kind) || null
}

function rememberSessionJob(job?: Pick<JobSummary, 'id' | 'kind'> | null) {
  if (!job?.id || !job.kind) return
  sessionJobIdsByKind[job.kind] = job.id
}

function forgetSessionJob(kind: string) {
  delete sessionJobIdsByKind[kind]
}

function sessionJobId(kind: string) {
  return sessionJobIdsByKind[kind]
}

function slugifyName(value: string) {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
}

function buildRecordDatasetRepoId(taskClass: string, recordMode: 'wrist' | 'external' | 'dual', datasetName = '') {
  const suffix =
    {
      wrist: 'wrist_camera',
      external: 'external_camera',
      dual: 'dual_camera',
    }[recordMode] || 'camera_record'
  const custom = slugifyName(datasetName)
  const base = custom || `${taskClass.replace(/-/g, '_')}_${suffix}`
  return `local/${base}`
}

function joinRootPath(rootPath: string | null | undefined, relativePath: string) {
  const normalizedRoot = (rootPath || '').replace(/\/+$/g, '')
  const normalizedRelative = relativePath.replace(/^\/+/g, '')
  if (!normalizedRoot) return normalizedRelative
  return `${normalizedRoot}/${normalizedRelative}`
}

function taskClassName(taskClass: string, tasks?: TaskClassRecord[] | null) {
  return tasks?.find((item) => item.slug === taskClass)?.name || taskClass
}

function displayProjectPath(path?: string | null) {
  if (!path) return '--'
  const normalized = path.replace(/\\/g, '/')
  const root = projectDisplayRoot.replace(/\\/g, '/')
  if (normalized === root) return '.'
  if (normalized.startsWith(`${root}/`)) return normalized.slice(root.length + 1)
  const rootParts = root.split('/').filter(Boolean)
  const rootName = rootParts[rootParts.length - 1]
  if (rootName) {
    const marker = `/${rootName}`
    const markerIndex = normalized.lastIndexOf(marker)
    if (markerIndex >= 0) {
      const suffix = normalized.slice(markerIndex + marker.length)
      if (!suffix) return '.'
      if (suffix.startsWith('/')) return suffix.slice(1)
    }
  }
  return path
}

function shortRepoId(value?: string | null) {
  if (!value) return '--'
  const trimmed = value.trim()
  if (!trimmed) return '--'
  const parts = trimmed.split('/')
  return parts[parts.length - 1] || trimmed
}

function buildTrainArtifacts(
  datasetRepoId: string,
  trainMode: DatasetVersion['train_mode'],
  visionCategory: DatasetVersion['vision_category'] = 'state_only',
  outputRoot = defaultProductOutputRoot,
) {
  const datasetSlug = (datasetRepoId.includes('/') ? datasetRepoId.split('/').slice(1).join('_') : datasetRepoId).replace(/\//g, '_')
  const suffix =
    trainMode === 'state_only_act'
      ? 'act_state_only'
      : visionCategory === 'external'
        ? 'act_external_rgb'
        : visionCategory === 'dual'
          ? 'act_dual_rgb'
          : 'act_wrist_rgb'
  const modelSlug = `${datasetSlug}_${suffix}`
  return {
    policyRepoId: `local/${modelSlug}`,
    outputDir: joinRootPath(outputRoot, `train/${modelSlug}`),
  }
}

function formatRecordPhase(phase: string) {
  return (
    {
      idle: '空闲',
      waiting_start: '等待开始',
      countdown: '准备中',
      recording: '录制中',
      interrupted: '等待处置',
      saving: '保存中',
      discarding: '废弃中',
      completed: '已完成',
      failed: '失败',
      stopped: '已停止',
      unknown: '未知',
    } as Record<string, string>
  )[phase] || phase
}

function trimLogText(text: string, maxLines = 18) {
  if (!text) return ''
  const lines = text.split(/\r?\n/)
  return lines.slice(-maxLines).join('\n').trim()
}

function formatRecordMode(recordMode?: string) {
  return (
    {
      wrist: '腕部摄像头录制',
      external: '外部摄像头录制',
      dual: '双摄像头录制',
      wrist_rgb: '腕部摄像头录制',
      state_only: '无图采集',
    } as Record<string, string>
  )[recordMode || ''] || recordMode || '--'
}

function cameraRoleLabel(value?: string | null) {
  return (
    {
      wrist: '腕部摄像头',
      fixed: '固定摄像头',
      external: '外部摄像头',
      none: '未配置',
    } as Record<string, string>
  )[value || ''] || value || '--'
}

function cameraConfigLabel(camera?: CameraRuntimeConfig | null) {
  if (!camera || camera.camera_type === 'none' || !camera.camera_index_or_path) return '未配置'
  return `${cameraRoleLabel(camera.camera_name)} / ${camera.camera_index_or_path}`
}

function configuredPreviewHint(camera?: CameraRuntimeConfig | null) {
  if (!camera || camera.camera_type === 'none' || !camera.camera_index_or_path) return '未配置'
  return `已配置 / ${camera.camera_index_or_path}`
}

function cameraRoleAssignLabel(role: 'wrist' | 'external') {
  return role === 'wrist' ? '腕部' : '环境'
}

function cameraPreviewStreamUrl(options: { role?: string; cameraIndexOrPath?: string | null }) {
  const params = new URLSearchParams()
  if (options.role) params.set('role', options.role)
  if (options.cameraIndexOrPath) params.set('camera_index_or_path', options.cameraIndexOrPath)
  return `/api/camera/preview/stream?${params.toString()}`
}

async function stopCameraPreview(options?: { role?: string; cameraIndexOrPath?: string | null }) {
  try {
    await request('/api/camera/preview/stop', {
      method: 'POST',
      body: JSON.stringify({
        role: options?.role || 'auto',
        camera_index_or_path: options?.cameraIndexOrPath ?? null,
      }),
    })
  } catch {
    // Ignore preview stop errors during page transitions or forced release.
  }
}

async function startCameraPreview(options?: { role?: string; cameraIndexOrPath?: string | null }) {
  try {
    await request('/api/camera/preview/start', {
      method: 'POST',
      body: JSON.stringify({
        role: options?.role || 'auto',
        camera_index_or_path: options?.cameraIndexOrPath ?? null,
      }),
    })
  } catch {
    // Ignore preview warm-up errors and let the image fallback handle them.
  }
}

function assignedRolesText(roles: string[]) {
  if (!roles.length) return '未分配'
  return roles
    .map((role) => cameraRoleAssignLabel(role === 'wrist' ? 'wrist' : 'external'))
    .join(' / ')
}

function summarizeDetectOutput(raw: string) {
  const lines = raw
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const picked = lines.filter((line) =>
    /(Candidate ports:|Motion scores:|moved_port|other_port|export LEADER_PORT|export FOLLOWER_PORT|No motion|Less than two readable ports|\[WARN\])/.test(
      line,
    ),
  )
  return picked.join('\n') || raw
}

function CameraPreviewImage({ src, alt, fallback }: { src: string; alt: string; fallback: string }) {
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    setLoaded(false)
    setFailed(false)
  }, [src])

  return (
    <div className="relative h-full w-full bg-black">
      {!failed ? (
        <img
          key={src}
          src={src}
          alt={alt}
          className={`h-full w-full object-contain transition ${loaded ? 'opacity-100' : 'opacity-0'}`}
          onLoad={() => {
            setLoaded(true)
            setFailed(false)
          }}
          onError={() => {
            setFailed(true)
          }}
        />
      ) : null}
      {!loaded && !failed ? (
        <div className="absolute inset-0 flex items-center justify-center text-sm text-zinc-500">正在加载画面...</div>
      ) : null}
      {failed ? (
        <div className="absolute inset-0 flex items-center justify-center text-center text-sm text-zinc-500">{fallback}</div>
      ) : null}
    </div>
  )
}

function WorkspaceStatCard({
  label,
  value,
  valueClassName = '',
  compact = false,
}: {
  label: string
  value: React.ReactNode
  valueClassName?: string
  compact?: boolean
}) {
  return (
    <div className={`flex min-w-0 flex-col rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3 ${compact ? '' : 'min-h-[98px]'}`}>
      <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">{label}</p>
      <div className={`${compact ? 'mt-2 min-w-0 text-sm' : 'mt-2 min-h-[2.5rem] min-w-0 text-[13px]'} break-words font-semibold leading-5 text-zinc-100 ${valueClassName}`}>
        {value}
      </div>
    </div>
  )
}

function CameraPreviewSection({
  gridClassName,
  children,
}: {
  gridClassName: string
  children: React.ReactNode
}) {
  return (
    <div>
      <p className="mb-3 text-xs uppercase tracking-[0.24em] text-zinc-500">相机预览</p>
      <div className={gridClassName}>{children}</div>
    </div>
  )
}

function CameraPreviewPanel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-3 text-xs uppercase tracking-[0.24em] text-zinc-500">{title}</p>
      <div className="camera-frame">{children}</div>
    </div>
  )
}

function visionCategoryLabel(category?: VisionCategory | string | null) {
  return (
    {
      wrist: '腕部摄像头',
      external: '外部摄像头',
      dual: '双摄像头',
      state_only: '无图',
    } as Record<string, string>
  )[category || ''] || '待分类'
}

function imageSourceText(imageKeys?: string[] | null) {
  if (!imageKeys?.length) return '无图像输入'
  return imageKeys
    .map((key) => {
      if (key === 'wrist') return '腕部相机'
      if (key === 'external') return '外部相机'
      return `${key} 相机`
    })
    .join(' + ')
}

function datasetTrainSummary(item: DatasetVersion) {
  if (item.vision_category === 'dual') return '双摄像头 + 机械臂状态 + 动作'
  if (item.vision_category === 'external') return '外部相机 + 机械臂状态 + 动作'
  if (item.vision_category === 'wrist') return '腕部相机 + 机械臂状态 + 动作'
  if (item.has_env_state || item.has_state) return '机械臂状态 + 动作'
  return '特征待确认'
}

function modelRunSummary(item: ModelVersion) {
  if (item.vision_category === 'dual') return '双摄像头 + 机械臂状态'
  if (item.vision_category === 'external') return '外部相机 + 机械臂状态'
  if (item.vision_category === 'wrist') return '腕部相机 + 机械臂状态'
  if (item.has_env_state || item.has_state) return '机械臂状态'
  return '特征待确认'
}

function StatusBadge({ status, compact = false }: { status: string; compact?: boolean }) {
  const tone = ({ running: 'bg-emerald-400/15 text-emerald-200 ring-emerald-400/20', stopping: 'bg-amber-400/15 text-amber-200 ring-amber-400/20', succeeded: 'bg-sky-400/15 text-sky-200 ring-sky-400/20', failed: 'bg-rose-400/15 text-rose-200 ring-rose-400/20', stopped: 'bg-zinc-400/15 text-zinc-200 ring-zinc-400/20', connecting: 'bg-zinc-400/15 text-zinc-200 ring-zinc-400/20', closed: 'bg-zinc-400/15 text-zinc-200 ring-zinc-400/20' } as Record<string, string>)[status] || 'bg-white/10 text-white ring-white/10'
  return (
    <span
      className={`inline-flex rounded-full font-medium ring-1 ${compact ? 'px-2.5 py-1 text-[11px]' : 'px-3 py-1 text-xs'} ${tone}`}
    >
      {statusLabel(status)}
    </span>
  )
}

function Section({ title, kicker, actions, children, className = '' }: { title: string; kicker?: string; actions?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={`panel-surface flex min-w-0 flex-col ${className}`}>
      <div className="mb-5 flex flex-col gap-3 border-b border-white/10 pb-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          {kicker ? <p className="panel-kicker">{kicker}</p> : null}
          <h2 className="panel-title">{title}</h2>
        </div>
        {actions}
      </div>
      <div className="min-h-0 flex-1">{children}</div>
    </section>
  )
}

function KeyValues({ items }: { items: Array<{ label: string; value: React.ReactNode }> }) {
  return (
    <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {items.map((item) => (
        <div key={item.label} className="flex min-h-[104px] flex-col rounded-2xl border border-white/10 bg-white/4 p-4">
          <dt className="text-xs uppercase tracking-[0.24em] text-zinc-500">{item.label}</dt>
          <dd
            className={`mt-2 min-h-[2.5rem] break-words whitespace-pre-line font-mono leading-5 text-zinc-100 ${
              typeof item.value === 'string' && item.value.includes('/dev/')
                ? 'text-[12px] md:text-[13px]'
                : 'text-[13px] md:text-sm'
            }`}
          >
            {item.value ?? '--'}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function StatusHint({ children }: { children: React.ReactNode }) {
  return <div className="mt-4 rounded-2xl border border-amber-300/20 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">{children}</div>
}

function JobConsole({ jobId, maxLines = 18, compact = false }: { jobId?: string; maxLines?: number; compact?: boolean }) {
  const [text, setText] = useState('')
  const [status, setStatus] = useState<'idle' | 'connecting' | 'running' | 'closed'>('idle')
  const displayText = useMemo(() => trimLogText(text, maxLines), [text, maxLines])

  useEffect(() => {
    if (!jobId) {
      setText('')
      setStatus('idle')
      return
    }
    let active = true
    setText('')
    setStatus('connecting')

    const run = async () => {
      try {
        const detail = await request<JobDetail>(`/api/jobs/${jobId}`)
        if (!active) return
        setText(detail.logs.join(''))
        setStatus(isActiveJob(detail) ? 'running' : 'closed')
      } catch {
        if (!active) return
        setStatus('closed')
      }
    }

    void run()
    const timer = window.setInterval(run, 800)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [jobId])

  return (
    <div className="terminal-wrap flex h-full min-h-[320px] flex-col">
      <div className="mb-3 flex items-center justify-between">
        <p className="panel-kicker">本次任务日志</p>
        <StatusBadge status={status} />
      </div>
      <pre className={`terminal-body flex-1 ${compact ? 'terminal-compact' : ''}`}>
        {displayText || '当前会话暂无任务日志。启动任务后，这里显示本次日志。'}
      </pre>
    </div>
  )
}

function RunningJobsPanel({ jobs }: { jobs: JobSummary[] }) {
  const running = useMemo(() => activeJobs(jobs), [jobs])
  const [stoppingId, setStoppingId] = useState<string>('')

  const handleStop = async (jobId: string) => {
    setStoppingId(jobId)
    try {
      await request(`/api/jobs/${jobId}/stop`, { method: 'POST' })
    } finally {
      window.setTimeout(() => setStoppingId((current) => (current === jobId ? '' : current)), 1200)
    }
  }

  return (
    <div className="mt-6 rounded-3xl border border-white/10 bg-white/[0.04] p-4">
      <div className="mb-4 flex items-center justify-between">
        <p className="text-[11px] uppercase tracking-[0.28em] text-zinc-500">当前运行中</p>
        <span className="text-xs text-zinc-500">{running.length ? `${running.length} 项` : '空闲'}</span>
      </div>
      {running.length ? (
        <div className="space-y-3">
          {running.map((job) => (
            <div key={job.id} className="rounded-[22px] border border-white/10 bg-black/25 px-3.5 py-3.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate text-[15px] font-semibold leading-5 text-zinc-100">{job.title}</p>
                  <p className="mt-1 text-xs text-zinc-500">{resourceText(jobResources(job.kind))}</p>
                </div>
                <StatusBadge status={job.status} compact />
              </div>
              <div className="mt-4 flex items-center justify-between gap-3">
                <p className="whitespace-nowrap text-[11px] text-zinc-500">{formatSidebarDate(job.started_at)}</p>
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    className="inline-flex min-w-[58px] items-center justify-center rounded-xl border border-white/12 bg-white/[0.03] px-3 py-2 text-xs font-medium text-zinc-200 transition hover:bg-white/[0.06] disabled:cursor-not-allowed disabled:opacity-50"
                    onClick={() => void handleStop(job.id)}
                    disabled={stoppingId === job.id || job.status === 'stopping'}
                  >
                    {stoppingId === job.id || job.status === 'stopping' ? '停止中' : '停止'}
                  </button>
                  <NavLink
                    className="inline-flex min-w-[70px] items-center justify-center whitespace-nowrap rounded-xl border border-lime-300/20 bg-lime-300/8 px-3 py-2 text-xs font-medium text-lime-200 transition hover:bg-lime-300/14 hover:text-lime-100"
                    to={routeForJob(job.kind)}
                  >
                    查看
                  </NavLink>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="rounded-2xl border border-dashed border-white/10 bg-white/[0.03] p-4 text-sm text-zinc-400">当前暂无运行中的任务。</div>
      )}
    </div>
  )
}

function Layout({ children }: { children: React.ReactNode }) {
  const { data: jobs } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const { profileId, profile, setProfileId } = useDeviceProfile()
  const layoutVariantClass = profile.layoutVariant === 'console_standard' ? '' : ''
  const [restartingServices, setRestartingServices] = useState(false)

  const handleRestartServices = async () => {
    if (restartingServices) return
    setRestartingServices(true)
    try {
      await request<{ status: string; message: string }>('/api/system/restart-all', { method: 'POST' })
      window.setTimeout(() => window.location.reload(), 6000)
    } catch (error) {
      setRestartingServices(false)
      window.alert(error instanceof Error ? `重启失败：${error.message}` : '重启失败')
    }
  }

  return (
    <div className={`min-h-screen bg-[#070b11] text-zinc-100 ${layoutVariantClass}`} data-layout-variant={profile.layoutVariant}>
      <div className="pointer-events-none fixed inset-0 bg-[radial-gradient(circle_at_top_left,rgba(172,255,77,0.16),transparent_34%),radial-gradient(circle_at_top_right,rgba(71,126,255,0.14),transparent_32%),linear-gradient(180deg,rgba(255,255,255,0.03),transparent_20%)]" />
      <div className="relative mx-auto flex min-h-screen max-w-[1680px] gap-4 px-4 py-4 lg:gap-6 lg:px-6">
        <aside className="hidden w-72 shrink-0 flex-col rounded-[28px] border border-white/10 bg-black/25 p-5 backdrop-blur xl:flex">
          <div className="rounded-3xl border border-lime-300/20 bg-lime-300/8 p-4 shadow-[0_0_60px_rgba(151,250,110,0.08)]">
            <div className="flex items-center gap-2">
              <p className="text-[11px] uppercase tracking-[0.3em] text-lime-200/80">{profile.consoleTitle}</p>
              <button
                type="button"
                className="inline-flex items-center rounded-full border border-lime-300/25 bg-white/6 px-2.5 py-1 text-[11px] font-medium text-lime-100 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-70"
                onClick={() => void handleRestartServices()}
                disabled={restartingServices}
                title="重启当前控制台的前后端服务"
              >
                {restartingServices ? '重启中...' : '重启服务'}
              </button>
            </div>
            <h1 className="mt-2 text-xl font-semibold tracking-[0.06em] text-white">{profile.consoleName}</h1>
            <label className="field mt-4">
              <span>设备型号</span>
              <select value={profileId} onChange={(event) => setProfileId(event.target.value as DeviceProfileId)}>
                {deviceProfiles.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <nav className="mt-8 space-y-2">
            {navItems.map((item) => {
              const Icon = item.icon
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  className={({ isActive }) =>
                    `flex items-center gap-3 rounded-2xl px-4 py-3 text-sm transition ${isActive ? 'bg-white/10 text-white shadow-[inset_0_0_0_1px_rgba(172,255,77,0.25)]' : 'text-zinc-400 hover:bg-white/6 hover:text-zinc-100'}`
                  }
                >
                  <Icon size={18} />
                  <span>{item.label}</span>
                </NavLink>
              )
            })}
          </nav>
          <RunningJobsPanel jobs={jobs || []} />
          <div className="mt-auto rounded-2xl border border-white/10 bg-white/5 p-4 text-xs text-zinc-400">{profile.consoleName}</div>
        </aside>
        <main className="min-w-0 flex-1 space-y-6">{children}</main>
      </div>
    </div>
  )
}

function DeviceStatusPage() {
  const { profile } = useDeviceProfile()
  const layout = deviceStatusLayoutClasses(profile.layoutVariant)
  const { data: status, refresh } = useSystemStatus(5000)
  const { data: cameraCandidates, refresh: refreshCandidates } = usePolling<CameraCandidate[]>(() => request('/api/cameras'), [], 4000)
  const { data: jobs, refresh: refreshJobs } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const [raw, setRaw] = useState('')
  const [message, setMessage] = useState('')
  const [detecting, setDetecting] = useState(false)
  const [assigningKey, setAssigningKey] = useState('')
  const [clearingJobs, setClearingJobs] = useState(false)
  const [previewNonce, setPreviewNonce] = useState(() => Date.now())
  const [manualPreviewRoles, setManualPreviewRoles] = useState<{ wrist: boolean; external: boolean }>({
    wrist: false,
    external: false,
  })
  const detectBlockers = useMemo(() => conflictsForResources(['serial'], jobs), [jobs])
  const detectBlockedReason = formatConflictReason(['serial'], detectBlockers)
  const activeRecordJob = jobs?.find((item) => item.kind === 'record' && isActiveJob(item))
  const activeRecordJobId = activeRecordJob?.id || ''
  const { data: recordControl } = usePolling<RecordControlState | null>(
    () => (activeRecordJobId ? request<RecordControlState>(`/api/record/${activeRecordJobId}/control`) : Promise.resolve(null)),
    [activeRecordJobId],
    800,
  )
  const wristReady = !!status?.wrist_camera?.camera_index_or_path && status?.wrist_camera?.camera_type !== 'none'
  const externalReady = !!status?.external_camera?.camera_index_or_path && status?.external_camera?.camera_type !== 'none'
  const configuredCameraCount = Number(wristReady) + Number(externalReady)
  const detectSummary = useMemo(() => summarizeDetectOutput(raw), [raw])
  const recordPreviewActive =
    !!activeRecordJob && !['completed', 'failed', 'stopped'].includes(recordControl?.phase || 'idle')
  const wristAssignedDevice = status?.wrist_camera?.camera_index_or_path || null
  const externalAssignedDevice = status?.external_camera?.camera_index_or_path || null
  const autoPreviewWrist = recordPreviewActive && wristReady && (recordControl?.record_mode || 'wrist') !== 'external'
  const autoPreviewExternal = recordPreviewActive && externalReady && (recordControl?.record_mode || 'wrist') !== 'wrist'
  const showWorkspaceWristPreview = autoPreviewWrist || (manualPreviewRoles.wrist && !!wristAssignedDevice)
  const showWorkspaceExternalPreview = autoPreviewExternal || (manualPreviewRoles.external && !!externalAssignedDevice)
  const previewDeviceSummary = useMemo(() => {
    const devices = new Set<string>()
    if (autoPreviewWrist && wristAssignedDevice) devices.add(wristAssignedDevice)
    if (autoPreviewExternal && externalAssignedDevice) devices.add(externalAssignedDevice)
    if (!recordPreviewActive && manualPreviewRoles.wrist && wristAssignedDevice) devices.add(wristAssignedDevice)
    if (!recordPreviewActive && manualPreviewRoles.external && externalAssignedDevice) devices.add(externalAssignedDevice)
    return devices.size ? Array.from(devices).join(' / ') : '--'
  }, [
    autoPreviewExternal,
    autoPreviewWrist,
    externalAssignedDevice,
    manualPreviewRoles.external,
    manualPreviewRoles.wrist,
    recordPreviewActive,
    wristAssignedDevice,
  ])
  const homeConsoleJobId = useMemo(() => activeJobs(jobs || [])[0]?.id || jobs?.[0]?.id || undefined, [jobs])
  const visibleRecentJobs = useMemo(() => (jobs || []).slice(0, 4), [jobs])
  const clearableJobCount = useMemo(() => (jobs || []).filter((job) => !isActiveJob(job)).length, [jobs])
  const videoDeviceSummary = useMemo(() => {
    const detectedCount = cameraCandidates?.length ?? status?.video_devices.length ?? 0
    if (wristAssignedDevice && externalAssignedDevice) return '腕部已分配\n外部已分配'
    if (wristAssignedDevice) return '腕部已分配'
    if (externalAssignedDevice) return '外部已分配'
    if (detectedCount <= 0) return '未识别'
    if (detectedCount === 1) return '1 台已识别'
    return `${detectedCount} 台已识别`
  }, [cameraCandidates, externalAssignedDevice, status?.video_devices.length, wristAssignedDevice])
  const defaultDetectPreviewPlan = useMemo(() => {
    const assignedWrist = status?.wrist_camera?.camera_type !== 'none' ? status?.wrist_camera?.camera_index_or_path || '' : ''
    const assignedExternal = status?.external_camera?.camera_type !== 'none' ? status?.external_camera?.camera_index_or_path || '' : ''
    const candidateDevices = (cameraCandidates || []).map((item) => item.device).filter(Boolean)
    const wristDevice = assignedWrist || candidateDevices.find((device) => device !== assignedExternal) || ''
    const externalDevice = assignedExternal || candidateDevices.find((device) => device !== wristDevice && device !== assignedWrist) || ''
    return {
      wrist: wristDevice,
      external: externalDevice,
    }
  }, [
    cameraCandidates,
    status?.external_camera?.camera_index_or_path,
    status?.external_camera?.camera_type,
    status?.wrist_camera?.camera_index_or_path,
    status?.wrist_camera?.camera_type,
  ])

  useEffect(() => {
    if (!manualPreviewRoles.wrist || wristAssignedDevice) return
    void stopCameraPreview({ role: 'wrist' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, wrist: false }))
  }, [manualPreviewRoles.wrist, wristAssignedDevice])

  useEffect(() => {
    if (!manualPreviewRoles.external || externalAssignedDevice) return
    void stopCameraPreview({ role: 'external' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, external: false }))
  }, [externalAssignedDevice, manualPreviewRoles.external])

  useEffect(() => {
    return () => {
      void stopCameraPreview()
    }
  }, [])

  useEffect(() => {
    if (activeRecordJob) return
    if (!recordControl) return
    if (!['completed', 'failed', 'stopped', 'succeeded'].includes(recordControl.job_status)) return
    forgetSessionJob('record')
  }, [activeRecordJob, recordControl])

  useEffect(() => {
    if (!activeRecordJob) return
    if (!manualPreviewRoles.wrist && !manualPreviewRoles.external) return
    void stopCameraPreview()
    setManualPreviewRoles({ wrist: false, external: false })
  }, [activeRecordJob, manualPreviewRoles.external, manualPreviewRoles.wrist])

  useEffect(() => {
    if (!autoPreviewWrist && !autoPreviewExternal) return
    setPreviewNonce(Date.now())
  }, [autoPreviewExternal, autoPreviewWrist])

  const refreshAll = async () => {
    await Promise.all([refresh(), refreshCandidates()])
    setPreviewNonce(Date.now())
  }

  const handleOpenPreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: true }))
    void startCameraPreview({ role })
  }
  const handleOpenPreviewRoles = async (roles: Array<'wrist' | 'external'>) => {
    setManualPreviewRoles((currentValue) => {
      const nextValue = { ...currentValue }
      roles.forEach((role) => {
        nextValue[role] = true
      })
      return nextValue
    })
    void Promise.all(roles.map((role) => startCameraPreview({ role })))
  }

  const handleClosePreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: false }))
    await stopCameraPreview({ role })
  }

  const handleClosePreviewRoles = async (roles: Array<'wrist' | 'external'>) => {
    setManualPreviewRoles((currentValue) => {
      const nextValue = { ...currentValue }
      roles.forEach((role) => {
        nextValue[role] = false
      })
      return nextValue
    })
    await Promise.all(roles.map((role) => stopCameraPreview({ role })))
  }

  const handleDetect = async () => {
    setDetecting(true)
    setRaw('')
    setMessage('准备中，请转动你认为的主机械臂。')
    const timers = [
      window.setTimeout(() => {
        setMessage('识别中，请继续转动主机械臂。')
      }, 1800),
      window.setTimeout(() => {
        setMessage('识别中，正在比较两侧机械臂的转动幅度。')
      }, 4200),
    ]
    try {
      const previewAssignments: Array<Promise<unknown>> = []
      if (defaultDetectPreviewPlan.wrist && defaultDetectPreviewPlan.wrist !== wristAssignedDevice) {
        previewAssignments.push(
          request('/api/cameras/assign', {
            method: 'POST',
            body: JSON.stringify({ role: 'wrist', camera_index_or_path: defaultDetectPreviewPlan.wrist, camera_type: 'opencv' }),
          }),
        )
      }
      if (defaultDetectPreviewPlan.external && defaultDetectPreviewPlan.external !== externalAssignedDevice) {
        previewAssignments.push(
          request('/api/cameras/assign', {
            method: 'POST',
            body: JSON.stringify({ role: 'external', camera_index_or_path: defaultDetectPreviewPlan.external, camera_type: 'opencv' }),
          }),
        )
      }
      if (previewAssignments.length) {
        await Promise.all(previewAssignments)
        await refreshAll()
      }
      const primedPreviewRoles = {
        wrist: !!defaultDetectPreviewPlan.wrist,
        external: !!defaultDetectPreviewPlan.external,
      }
      setManualPreviewRoles(primedPreviewRoles)
      void Promise.all(
        (['wrist', 'external'] as const)
          .filter((role) => primedPreviewRoles[role])
          .map((role) => startCameraPreview({ role })),
      )
      setPreviewNonce(Date.now())
      const result = await request<{
        raw_output: string
        leader_port?: string | null
        follower_port?: string | null
        runtime_config?: {
          wrist_camera?: CameraRuntimeConfig | null
          external_camera?: CameraRuntimeConfig | null
        }
      }>('/api/devices/detect', {
        method: 'POST',
        body: JSON.stringify({ duration: 3.0, ready_delay: 2.0 }),
      })
      setRaw(result.raw_output)
      const nextPreviewRoles = {
        wrist: !!result.runtime_config?.wrist_camera?.camera_index_or_path && result.runtime_config?.wrist_camera?.camera_type !== 'none',
        external: !!result.runtime_config?.external_camera?.camera_index_or_path && result.runtime_config?.external_camera?.camera_type !== 'none',
      }
      const rolesToClose = (['wrist', 'external'] as const).filter((role) => !nextPreviewRoles[role] && primedPreviewRoles[role])
      if (rolesToClose.length) {
        await Promise.all(rolesToClose.map((role) => stopCameraPreview({ role })))
      }
      setManualPreviewRoles(nextPreviewRoles)
      void Promise.all(
        (['wrist', 'external'] as const)
          .filter((role) => nextPreviewRoles[role])
          .map((role) => startCameraPreview({ role })),
      )
      setPreviewNonce(Date.now())
      setMessage('')
      await refreshAll()
    } catch (error) {
      const messageText = error instanceof Error ? error.message : String(error)
      setRaw(messageText)
      setMessage('主从机检测失败。')
    } finally {
      timers.forEach((timer) => window.clearTimeout(timer))
      setDetecting(false)
    }
  }

  const handleAssignCamera = async (role: 'wrist' | 'external', device: string) => {
    const nextKey = `${role}:${device}`
    setAssigningKey(nextKey)
    setMessage('')
    try {
      await stopCameraPreview({ role })
      setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: false }))
      await request('/api/cameras/assign', {
        method: 'POST',
        body: JSON.stringify({ role, camera_index_or_path: device, camera_type: 'opencv' }),
      })
      setMessage(`${device} 已设为${cameraRoleAssignLabel(role)}摄像头。`)
      await refreshAll()
      setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: true }))
      void startCameraPreview({ role })
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error))
    } finally {
      setAssigningKey('')
    }
  }

  const handleClearJobRecords = async () => {
    setClearingJobs(true)
    try {
      await request<{ deleted_rows: number; deleted_logs: number }>('/api/jobs/clear', {
        method: 'POST',
      })
      await refreshJobs()
    } finally {
      setClearingJobs(false)
    }
  }

  return (
    <Layout>
      <div className="flex flex-col gap-6 lg:h-[calc(150vh-2rem)]">
        <div className={layout.primaryGrid}>
          <Section
            title="设备操作"
            kicker="设备"
            className="h-full overflow-hidden"
            actions={<button className="action-button" onClick={() => void refreshAll()}>刷新状态</button>}
          >
            <div className="flex h-full min-h-0 flex-col gap-4 overflow-hidden pr-1">
              <div className={layout.leftMetrics}>
                <Metric icon={<Cpu size={16} />} label="CUDA" value={status?.cuda_available ? '可用' : '不可用'} compact />
                <Metric icon={<Cable size={16} />} label="主手" value={status?.leader_port || '--'} compact />
                <Metric icon={<Cable size={16} />} label="从手" value={status?.follower_port || '--'} compact />
                <Metric icon={<Camera size={16} />} label="相机已分配" value={String(configuredCameraCount)} compact />
              </div>

              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <p className="mb-3 text-xs uppercase tracking-[0.22em] text-zinc-500">当前状态</p>
                <KeyValues
                  items={[
                    { label: 'Python 版本', value: status?.python_version },
                    { label: '显卡', value: status?.gpu_name || '--' },
                    { label: '主手串口', value: status?.leader_port },
                    { label: '从手串口', value: status?.follower_port },
                    { label: '视频设备', value: videoDeviceSummary },
                    { label: '配置文件', value: displayProjectPath(status?.runtime_env_file) },
                  ]}
                />
              </div>

              <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <p className="text-sm font-semibold text-zinc-100">主从机检测</p>
                    <p className="mt-1 text-sm text-zinc-400">转动主机械臂后开始识别主从串口。</p>
                  </div>
                  <button className="action-button" onClick={() => void handleDetect()} disabled={detecting || !!detectBlockedReason}>
                    {detecting ? '检测中...' : detectBlockedReason ? '串口占用中' : '开始检测'}
                  </button>
                </div>
                {detectBlockedReason ? <StatusHint>{detectBlockedReason}</StatusHint> : null}
                {message ? (
                  <div className={`mt-4 rounded-2xl border px-4 py-3 text-sm ${detecting ? 'border-amber-300/20 bg-amber-400/10 text-amber-100' : 'border-lime-300/20 bg-lime-300/10 text-lime-100'}`}>
                    {message}
                  </div>
                ) : null}
                {raw ? (
                  <div className="mt-4 min-h-0 flex-1">
                    <div className="rounded-2xl border border-white/10 bg-black/20 p-4">
                      <p className="text-xs uppercase tracking-[0.24em] text-zinc-500">检测摘要</p>
                      <pre className="mt-3 whitespace-pre-wrap break-words font-mono text-xs leading-6 text-zinc-200">{detectSummary}</pre>
                    </div>
                  </div>
                ) : (
                  <div className="mt-4 flex min-h-0 flex-1 items-center rounded-2xl border border-dashed border-white/10 bg-black/15 p-4 text-sm text-zinc-500">
                    开始检测后，这里显示结果摘要。
                  </div>
                )}
              </div>
            </div>
          </Section>

          <Section title="设备工作区" kicker="工作区" className="h-full overflow-hidden">
            <div className="flex h-full min-h-0 flex-col gap-4 overflow-hidden pr-1">
              <div className={layout.rightSummary}>
                <WorkspaceStatCard label="腕部摄像头" value={cameraConfigLabel(status?.wrist_camera)} compact />
                <WorkspaceStatCard label="外部摄像头" value={cameraConfigLabel(status?.external_camera)} compact />
                <WorkspaceStatCard label="录制状态" value={recordPreviewActive ? '录制共享流中' : '空闲'} compact />
                <WorkspaceStatCard label="预览设备" value={previewDeviceSummary} valueClassName="font-mono text-xs" compact />
              </div>

              <CameraPreviewSection gridClassName={layout.previewGrid}>
                <CameraPreviewPanel title="腕部摄像头">
                  {wristReady && wristAssignedDevice ? (
                    showWorkspaceWristPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: autoPreviewWrist ? 'auto' : 'wrist' })}&t=${previewNonce}`}
                          alt="device wrist preview"
                          fallback="当前无法打开腕部相机。"
                        />
                        {autoPreviewWrist ? (
                          <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                            录制共享画面
                          </div>
                        ) : (
                          <button
                            className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                            type="button"
                            onClick={() => void handleClosePreviewRoles(['wrist', 'external'])}
                          >
                            关闭预览
                          </button>
                        )}
                      </>
                    ) : (
                      <button
                        className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55 disabled:cursor-not-allowed disabled:text-zinc-600"
                        type="button"
                        disabled={!!activeRecordJob}
                        onClick={() => void handleOpenPreview('wrist')}
                      >
                        <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">
                          {activeRecordJob ? '录制任务准备中' : '点击预览'}
                        </span>
                      </button>
                    )
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">腕部相机未配置</div>
                  )}
                </CameraPreviewPanel>

                <CameraPreviewPanel title="外部摄像头">
                  {externalReady && externalAssignedDevice ? (
                    showWorkspaceExternalPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: autoPreviewExternal ? 'auto' : 'external' })}&t=${previewNonce}`}
                          alt="device external preview"
                          fallback="当前无法打开外部相机。"
                        />
                        {autoPreviewExternal ? (
                          <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                            录制共享画面
                          </div>
                        ) : (
                          <button
                            className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                            type="button"
                            onClick={() => void handleClosePreviewRoles(['wrist', 'external'])}
                          >
                            关闭预览
                          </button>
                        )}
                      </>
                    ) : (
                      <button
                        className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55 disabled:cursor-not-allowed disabled:text-zinc-600"
                        type="button"
                        disabled={!!activeRecordJob}
                        onClick={() => void handleOpenPreview('external')}
                      >
                        <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">
                          {activeRecordJob ? '录制任务准备中' : '点击预览'}
                        </span>
                      </button>
                    )
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">外部相机未配置</div>
                  )}
                </CameraPreviewPanel>
              </CameraPreviewSection>

              <div className="flex min-h-0 flex-1 flex-col rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <div className="mb-4 flex items-center justify-between gap-4">
                  <p className="text-sm font-semibold text-zinc-100">相机分配</p>
                  <button className="ghost-button" onClick={() => void refreshAll()}>
                    刷新列表
                  </button>
                </div>
                {cameraCandidates?.length ? (
                  <div className="grid min-h-0 flex-1 content-start gap-3 overflow-auto pr-1">
                    {cameraCandidates.map((item) => (
                      <div key={item.device} className="rounded-xl border border-white/10 bg-black/20 px-3 py-2.5">
                        <div className="grid gap-2 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <p className="min-w-0 truncate text-sm font-semibold text-zinc-100">{item.label || item.device}</p>
                              <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-zinc-400">{assignedRolesText(item.assigned_roles)}</span>
                            </div>
                            <p className="mt-1 truncate font-mono text-[11px] text-zinc-500">
                              {item.device}
                              {item.node_count && item.node_count > 1 ? ` · ${item.node_count} 节点` : ''}
                              {item.nodes?.length ? ` · ${item.nodes.join('、')}` : ''}
                            </p>
                          </div>
                          <div className="flex flex-wrap gap-1.5 lg:justify-end">
                            <button className="ghost-button px-2.5 py-1.5 text-[11px]" onClick={() => void handleAssignCamera('wrist', item.device)} disabled={!!assigningKey}>
                              {assigningKey === `wrist:${item.device}` ? '设置中' : item.assigned_roles.includes('wrist') ? '腕部' : '设腕部'}
                            </button>
                            <button className="ghost-button px-2.5 py-1.5 text-[11px]" onClick={() => void handleAssignCamera('external', item.device)} disabled={!!assigningKey}>
                              {assigningKey === `external:${item.device}` ? '设置中' : item.assigned_roles.includes('external') ? '环境' : '设环境'}
                            </button>
                            {(() => {
                              const itemPreviewRoles = item.assigned_roles.filter((role): role is 'wrist' | 'external' => role === 'wrist' || role === 'external')
                              const itemPreviewVisible = !recordPreviewActive && itemPreviewRoles.some((role) => manualPreviewRoles[role])
                              if (!itemPreviewRoles.length) {
                                return (
                                  <button className="ghost-button px-2.5 py-1.5 text-[11px]" type="button" disabled>
                                    先分配
                                  </button>
                                )
                              }
                              return itemPreviewVisible ? (
                                <button className="ghost-button px-2.5 py-1.5 text-[11px]" onClick={() => void handleClosePreviewRoles(itemPreviewRoles)}>
                                  关闭
                                </button>
                              ) : (
                                <button className="ghost-button px-2.5 py-1.5 text-[11px]" onClick={() => void handleOpenPreviewRoles(itemPreviewRoles)} disabled={!!activeRecordJob}>
                                  {activeRecordJob ? '准备中' : '预览'}
                                </button>
                              )
                            })()}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="flex min-h-0 flex-1 items-center justify-center">
                    <div className="empty-state w-full">当前没有可用的视频设备。</div>
                  </div>
                )}
              </div>
            </div>
          </Section>
        </div>

        <div className={layout.bottomGrid}>
          <JobConsole jobId={homeConsoleJobId} maxLines={12} compact />

          <Section
            title="近期任务"
            kicker="任务"
            className="h-full"
            actions={
              <button className="ghost-button" onClick={() => void handleClearJobRecords()} disabled={!clearableJobCount || clearingJobs}>
                {clearingJobs ? '清除中' : '清除记录'}
              </button>
            }
          >
            <div className="grid gap-3">
              {visibleRecentJobs.length ? (
                visibleRecentJobs.map((job) => (
                  <div key={job.id} className="rounded-2xl border border-white/10 bg-white/4 p-4">
                    <div className="flex items-center justify-between gap-4">
                      <div>
                        <p className="text-sm font-semibold text-zinc-100">{job.title}</p>
                        <p className="mt-1 text-xs text-zinc-500">{formatDate(job.started_at)}</p>
                      </div>
                      <StatusBadge status={job.status} />
                    </div>
                  </div>
                ))
              ) : (
                <div className="empty-state">当前没有需要显示的近期任务。</div>
              )}
            </div>
          </Section>
        </div>
      </div>
    </Layout>
  )
}

function TeleopPage() {
  const { profile } = useDeviceProfile()
  const layout = teleopLayoutClasses(profile.layoutVariant)
  const { data: jobs, refresh } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const { data: status } = useSystemStatus(5000)
  const { data: previewStatus } = usePolling<CameraPreviewStatus>(() => request('/api/camera/preview/status'), [], 1200)
  const [activeJobId, setActiveJobId] = useState<string>()
  const [manualPreviewRoles, setManualPreviewRoles] = useState<{ wrist: boolean; external: boolean }>({
    wrist: false,
    external: false,
  })
  const [previewNonce, setPreviewNonce] = useState(() => Date.now())
  const current = useMemo(
    () =>
      jobs?.find((item) => item.id === activeJobId) ||
      jobs?.find((item) => item.kind === 'teleop' && isActiveJob(item)),
    [jobs, activeJobId],
  )
  const teleopBlockers = useMemo(() => conflictsForResources(['serial'], jobs), [jobs])
  const teleopExternalBlockers = useMemo(() => blockersExcludingKinds(teleopBlockers, ['teleop']), [teleopBlockers])
  const teleopBlockedReason = formatConflictReason(['serial'], teleopExternalBlockers)
  const wristReady = !!status?.wrist_camera?.camera_index_or_path && status?.wrist_camera?.camera_type !== 'none'
  const externalReady = !!status?.external_camera?.camera_index_or_path && status?.external_camera?.camera_type !== 'none'
  const teleopPreviewActive = !!current && !!previewStatus?.teleop_active
  const teleopPreviewRoles = useMemo(() => previewStatus?.teleop_roles || [], [previewStatus?.teleop_roles])
  const showTeleopWristPreview = teleopPreviewActive && teleopPreviewRoles.includes('wrist')
  const showTeleopExternalPreview = teleopPreviewActive && teleopPreviewRoles.includes('external')
  const showManualWristPreview = !teleopPreviewActive && manualPreviewRoles.wrist
  const showManualExternalPreview = !teleopPreviewActive && manualPreviewRoles.external

  const handleStart = async () => {
    const result = await request<JobSummary>('/api/teleop/start', { method: 'POST' })
    setActiveJobId(result.id)
    rememberSessionJob(result)
    await refresh()
  }

  const handleStop = async () => {
    if (!current?.id) return
    await request(`/api/jobs/${current.id}/stop`, { method: 'POST' })
    setActiveJobId(current.id)
    await refresh()
  }

  useEffect(() => {
    if (!manualPreviewRoles.wrist || wristReady) return
    void stopCameraPreview({ role: 'wrist' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, wrist: false }))
  }, [manualPreviewRoles.wrist, wristReady])

  useEffect(() => {
    if (!manualPreviewRoles.external || externalReady) return
    void stopCameraPreview({ role: 'external' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, external: false }))
  }, [externalReady, manualPreviewRoles.external])

  useEffect(() => {
    return () => {
      void stopCameraPreview()
    }
  }, [])

  useEffect(() => {
    if (!current) return
    if (!previewStatus?.teleop_active) return
    if (manualPreviewRoles.wrist || manualPreviewRoles.external) {
      setManualPreviewRoles({ wrist: false, external: false })
    }
    setPreviewNonce(Date.now())
  }, [current?.id, manualPreviewRoles.external, manualPreviewRoles.wrist, previewStatus?.teleop_active])

  const handleOpenPreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: true }))
    void startCameraPreview({ role })
  }

  const handleClosePreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: false }))
    await stopCameraPreview({ role })
  }

  return (
    <Layout>
      <div className="flex flex-col gap-6 lg:h-[calc(150vh-2rem)]">
        <div className={layout.primaryGrid}>
          <Section
            title="遥操作控制"
            kicker="遥操作"
            className="h-full overflow-hidden"
            actions={
              <div className="flex gap-3">
                <button className="action-button" onClick={() => void handleStart()} disabled={!!current || !!teleopBlockedReason}>
                  {current ? '遥操作运行中' : teleopBlockedReason ? '串口占用中' : '启动遥操作'}
                </button>
                <button className="danger-button" onClick={() => void handleStop()} disabled={!current || current.status === 'stopping'}>
                  {current?.status === 'stopping' ? '停止中...' : '停止'}
                </button>
              </div>
            }
          >
            <div className="flex h-full min-h-0 flex-col gap-4 overflow-auto pr-1">
              <div className={layout.statusGrid}>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前状态</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">{current ? statusLabel(current.status) : '空闲'}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">资源占用</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">{current ? '机械臂串口已占用' : '未占用'}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">控制模式</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">主从实时跟随</p>
                </div>
              </div>

              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 text-sm text-zinc-300">
                启动后可直接进行主从遥操作。停止时系统会自动安全结束任务，并释放当前会话。
              </div>

              {!current && teleopBlockedReason ? <StatusHint>{teleopBlockedReason}</StatusHint> : null}

              <div className={layout.statusGrid}>
                <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">启动控制</p>
                  <p className="mt-2 text-sm text-zinc-300">确认当前没有录制、执行或其他串口任务占用后，再启动遥操作。</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">运行阶段</p>
                  <p className="mt-2 text-sm text-zinc-300">运行中保持主从同步，网页不承担控制逻辑，只负责发起和停止会话。</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">停止策略</p>
                  <p className="mt-2 text-sm text-zinc-300">停止后任务会进入安全结束流程，串口资源回到可用状态。</p>
                </div>
              </div>
            </div>
          </Section>

          <Section title="遥操作工作区" kicker="工作区" className="h-full overflow-hidden">
            <div className="flex h-full min-h-0 flex-col gap-4 overflow-auto pr-1">
              <div className={layout.workspaceStatusGrid}>
                <WorkspaceStatCard label="当前状态" value={current ? statusLabel(current.status) : '待启动'} compact />
                <WorkspaceStatCard label="控制模式" value="主从实时跟随" compact />
                <WorkspaceStatCard label="腕部摄像头" value={cameraConfigLabel(status?.wrist_camera)} compact />
                <WorkspaceStatCard label="外部摄像头" value={cameraConfigLabel(status?.external_camera)} compact />
              </div>

              <CameraPreviewSection gridClassName={layout.previewGrid}>
                <CameraPreviewPanel title="腕部摄像头">
                  {wristReady ? (
                    showTeleopWristPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: 'wrist' })}&t=${previewNonce}`}
                          alt="teleop wrist preview"
                          fallback="当前无法打开腕部相机。"
                        />
                        <span className="absolute right-3 top-3 rounded-full border border-lime-300/20 bg-black/60 px-3 py-1 text-[11px] text-lime-100">
                          遥操作共享画面
                        </span>
                      </>
                    ) : current ? (
                      <button
                        className="flex h-full w-full flex-col items-center justify-center gap-3 bg-zinc-950/40 px-6 text-sm text-zinc-300 transition hover:bg-zinc-950/55"
                        type="button"
                        onClick={() => void handleOpenPreview('wrist')}
                      >
                        <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">共享流准备中</span>
                        <span className="text-xs text-zinc-500">如果未自动出画面，可先点击手动预览</span>
                      </button>
                    ) : showManualWristPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: 'wrist' })}&t=${previewNonce}`}
                          alt="teleop wrist preview"
                          fallback="当前无法打开腕部相机。"
                        />
                        <button
                          className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                          type="button"
                          onClick={() => void handleClosePreview('wrist')}
                        >
                          关闭预览
                        </button>
                      </>
                    ) : (
                      <button
                        className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55"
                        type="button"
                        onClick={() => void handleOpenPreview('wrist')}
                      >
                        <span className="flex flex-col items-center gap-2 px-6 text-center">
                          <span className="rounded-full border border-lime-300/20 bg-lime-400/10 px-4 py-2 text-lime-100">
                            {configuredPreviewHint(status?.wrist_camera)}
                          </span>
                          <span className="text-xs text-zinc-500">点击预览</span>
                        </span>
                      </button>
                    )
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">腕部相机未配置</div>
                  )}
                </CameraPreviewPanel>

                <CameraPreviewPanel title="外部摄像头">
                  {externalReady ? (
                    showTeleopExternalPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: 'external' })}&t=${previewNonce}`}
                          alt="teleop external preview"
                          fallback="当前无法打开外部相机。"
                        />
                        <span className="absolute right-3 top-3 rounded-full border border-lime-300/20 bg-black/60 px-3 py-1 text-[11px] text-lime-100">
                          遥操作共享画面
                        </span>
                      </>
                    ) : current ? (
                      <button
                        className="flex h-full w-full flex-col items-center justify-center gap-3 bg-zinc-950/40 px-6 text-sm text-zinc-300 transition hover:bg-zinc-950/55"
                        type="button"
                        onClick={() => void handleOpenPreview('external')}
                      >
                        <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">共享流准备中</span>
                        <span className="text-xs text-zinc-500">如果未自动出画面，可先点击手动预览</span>
                      </button>
                    ) : showManualExternalPreview ? (
                      <>
                        <CameraPreviewImage
                          src={`${cameraPreviewStreamUrl({ role: 'external' })}&t=${previewNonce}`}
                          alt="teleop external preview"
                          fallback="当前无法打开外部相机。"
                        />
                        <button
                          className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                          type="button"
                          onClick={() => void handleClosePreview('external')}
                        >
                          关闭预览
                        </button>
                      </>
                    ) : (
                      <button
                        className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55"
                        type="button"
                        onClick={() => void handleOpenPreview('external')}
                      >
                        <span className="flex flex-col items-center gap-2 px-6 text-center">
                          <span className="rounded-full border border-lime-300/20 bg-lime-400/10 px-4 py-2 text-lime-100">
                            {configuredPreviewHint(status?.external_camera)}
                          </span>
                          <span className="text-xs text-zinc-500">点击预览</span>
                        </span>
                      </button>
                    )
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">外部相机未配置</div>
                  )}
                </CameraPreviewPanel>
              </CameraPreviewSection>

              {current ? (
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <p className="text-lg font-semibold text-zinc-100">{current.title}</p>
                      <p className="mt-2 text-sm text-zinc-400">当前会话已建立，主从遥操作正在运行。</p>
                    </div>
                    <StatusBadge status={current.status} />
                  </div>
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                      <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">任务编号</p>
                      <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{current.id}</p>
                    </div>
                    <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                      <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">日志位置</p>
                      <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{displayProjectPath(current.log_path)}</p>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="flex min-h-[260px] flex-1 items-center justify-center rounded-2xl border border-dashed border-white/10 bg-white/[0.03] p-6 text-sm text-zinc-500">
                  启动遥操作后，这里显示当前会话状态与任务信息。
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">执行建议</p>
                  <p className="mt-2 text-sm text-zinc-300">先完成设备检测与相机配置，再进入遥操作，会更方便后续录制和执行。</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">安全提醒</p>
                  <p className="mt-2 text-sm text-zinc-300">实际操作前请确认机械臂活动范围和现场安全，避免启动后立即碰撞。</p>
                </div>
              </div>
            </div>
          </Section>
        </div>

        <div className={layout.bottomGrid}>
          <JobConsole jobId={current?.id || sessionJobId('teleop') || undefined} maxLines={12} compact />
          <Section title="操作说明" kicker="说明" className="h-full">
            <div className="grid gap-3">
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 text-sm text-zinc-300">
                遥操作页负责发起和停止主从实时跟随，不额外承载录制或训练逻辑。
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 text-sm text-zinc-300">
                如果提示串口占用，先回到录制、执行或设备页结束当前串口任务，再重新启动遥操作。
              </div>
            </div>
          </Section>
        </div>
      </div>
    </Layout>
  )
}

function RecordPage() {
  const { profile } = useDeviceProfile()
  const [form, setForm] = useState(loadRecordForm)
  const [manualPreviewRoles, setManualPreviewRoles] = useState<{ wrist: boolean; external: boolean }>({
    wrist: false,
    external: false,
  })
  const [previewNonce, setPreviewNonce] = useState(() => Date.now())
  const { data: tasks } = usePolling<TaskClassRecord[]>(() => request('/api/tasks'), [], 6000)
  const { data: jobs, refresh } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const { data: status } = useSystemStatus(5000)
  const current = jobs?.find((item) => item.kind === 'record' && isActiveJob(item))
  const recordBlockers = useMemo(() => conflictsForResources(['serial'], jobs), [jobs])
  const recordExternalBlockers = useMemo(() => blockersExcludingKinds(recordBlockers, ['record']), [recordBlockers])
  const recordBlockedReason = formatConflictReason(['serial'], recordExternalBlockers)
  const wristRepoId = useMemo(() => buildRecordDatasetRepoId(form.task_class, 'wrist', form.dataset_name), [form.task_class, form.dataset_name])
  const externalRepoId = useMemo(() => buildRecordDatasetRepoId(form.task_class, 'external', form.dataset_name), [form.task_class, form.dataset_name])
  const dualRepoId = useMemo(() => buildRecordDatasetRepoId(form.task_class, 'dual', form.dataset_name), [form.task_class, form.dataset_name])
  const controlJobId = current?.id || sessionJobId('record') || ''
  const { data: recordControl, refresh: refreshRecordControl } = usePolling<RecordControlState | null>(
    () => (controlJobId ? request<RecordControlState>(`/api/record/${controlJobId}/control`) : Promise.resolve(null)),
    [controlJobId],
    800,
  )
  const canStartEpisode = !!current && ['idle', 'waiting_start'].includes(recordControl?.phase || 'idle')
  const canSaveEpisode = !!current && ['recording', 'interrupted'].includes(recordControl?.phase || '')
  const canDiscardEpisode = !!current && ['recording', 'interrupted'].includes(recordControl?.phase || '')
  const wristReady = !!status?.wrist_camera?.camera_index_or_path && status?.wrist_camera?.camera_type !== 'none'
  const externalReady = !!status?.external_camera?.camera_index_or_path && status?.external_camera?.camera_type !== 'none'
  const recordPreviewActive = !!current && !['completed', 'failed', 'stopped'].includes(recordControl?.phase || 'idle')
  const autoPreviewWrist = recordPreviewActive && wristReady
  const autoPreviewExternal = recordPreviewActive && externalReady
  const showWristPreview = autoPreviewWrist || (!recordPreviewActive && manualPreviewRoles.wrist)
  const showExternalPreview = autoPreviewExternal || (!recordPreviewActive && manualPreviewRoles.external)

  useEffect(() => {
    if (!tasks?.length) return
    if (tasks.some((item) => item.slug === form.task_class)) return
    const next = tasks[0]
    setForm((currentValue) => ({
      ...currentValue,
      task_class: next.slug,
    }))
  }, [tasks, form.task_class])

  useEffect(() => {
    if (typeof window === 'undefined') return
    window.localStorage.setItem(recordFormStorageKey, JSON.stringify(form))
  }, [form])

  useEffect(() => {
    if (!manualPreviewRoles.wrist || wristReady) return
    void stopCameraPreview({ role: 'wrist' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, wrist: false }))
  }, [manualPreviewRoles.wrist, wristReady])

  useEffect(() => {
    if (!manualPreviewRoles.external || externalReady) return
    void stopCameraPreview({ role: 'external' })
    setManualPreviewRoles((currentValue) => ({ ...currentValue, external: false }))
  }, [externalReady, manualPreviewRoles.external])

  useEffect(() => {
    if (current && (manualPreviewRoles.wrist || manualPreviewRoles.external)) {
      void stopCameraPreview()
      setManualPreviewRoles({ wrist: false, external: false })
    }
  }, [current, manualPreviewRoles.external, manualPreviewRoles.wrist])

  useEffect(() => {
    return () => {
      void stopCameraPreview()
    }
  }, [])

  const handleOpenPreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: true }))
    void startCameraPreview({ role })
  }

  const handleClosePreview = async (role: 'wrist' | 'external') => {
    setManualPreviewRoles((currentValue) => ({ ...currentValue, [role]: false }))
    await stopCameraPreview({ role })
  }

  const handleStart = async (recordMode: 'wrist' | 'external' | 'dual') => {
    await stopCameraPreview()
    const datasetRepoId = buildRecordDatasetRepoId(form.task_class, recordMode, form.dataset_name)
    const result = await request<JobSummary>('/api/record/start', {
      method: 'POST',
      body: JSON.stringify({
        ...form,
        task_label: taskClassName(form.task_class, tasks),
        record_mode: recordMode,
        dataset_repo_id: datasetRepoId,
      }),
    })
    rememberSessionJob(result)
    await refresh()
    await refreshRecordControl()
  }

  const handleStop = async () => {
    if (!current?.id) return
    await request(`/api/jobs/${current.id}/stop`, { method: 'POST' })
    await refresh()
    await refreshRecordControl()
  }

  const handleEpisodeAction = async (action: 'start' | 'save' | 'discard') => {
    if (!current?.id) return
    await request(`/api/record/${current.id}/episodes/${action}`, { method: 'POST' })
    await refreshRecordControl()
  }

  const selectedTaskLabel = taskClassName(form.task_class, tasks)
  const activeDatasetPath = recordControl?.dataset_repo_id
    ? displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, recordControl.dataset_repo_id))
    : '--'
  const primaryGridClassName = workspacePrimaryGridClasses(profile.layoutVariant)
  const previewGridClassName = workspacePreviewGridClasses(profile.layoutVariant)
  const recordModeCards = [
    {
      key: 'wrist' as const,
      title: '腕部',
      subtitle: cameraConfigLabel(status?.wrist_camera),
      dataset: displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, wristRepoId)),
      ready: wristReady,
      readyLabel: wristReady ? '已就绪' : '未配置',
      buttonLabel: wristReady ? '启动腕部录制' : '请先配置腕部相机',
    },
    {
      key: 'external' as const,
      title: '外部',
      subtitle: cameraConfigLabel(status?.external_camera),
      dataset: displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, externalRepoId)),
      ready: externalReady,
      readyLabel: externalReady ? '已就绪' : '未配置',
      buttonLabel: externalReady ? '启动外部录制' : '请先配置外部相机',
    },
    {
      key: 'dual' as const,
      title: '双摄',
      subtitle: wristReady && externalReady ? '两路相机已就绪' : '请先配置两路相机',
      dataset: displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, dualRepoId)),
      ready: wristReady && externalReady,
      readyLabel: wristReady && externalReady ? '已就绪' : '未配置',
      buttonLabel: wristReady && externalReady ? '启动双摄录制' : '请先配置两路相机',
    },
  ]

  return (
    <Layout>
      <div className="flex flex-col gap-6 lg:h-[calc(150vh-2rem)]">
        <div className={primaryGridClassName}>
          <Section title="采集配置" kicker="采集" className="h-full overflow-hidden">
          <div className="flex h-full min-h-0 flex-col gap-4 overflow-hidden">
            <form className="grid gap-3 md:grid-cols-2" onSubmit={(event) => { event.preventDefault() }}>
              <label className="field">
                <span>任务类</span>
                <select
                  value={form.task_class}
                  onChange={(event) => {
                    const nextSlug = event.target.value
                    setForm((currentValue) => ({
                      ...currentValue,
                      task_class: nextSlug,
                    }))
                  }}
                >
                  {(tasks || []).map((task) => (
                    <option key={task.id} value={task.slug}>
                      {task.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>任务名称</span>
                <input value={selectedTaskLabel} readOnly />
              </label>
              <label className="field">
                <span>数据集名称</span>
                <input value={form.dataset_name} onChange={(event) => setForm((currentValue) => ({ ...currentValue, dataset_name: event.target.value }))} placeholder="例如 left_pick_right_place" />
              </label>
              <label className="field">
                <span>采集集数</span>
                <input value={form.num_episodes} onChange={(event) => setForm((currentValue) => ({ ...currentValue, num_episodes: Number(event.target.value) }))} />
              </label>
              <label className="field">
                <span>单集最长时长（秒，可选）</span>
                <input value={form.episode_time_s} onChange={(event) => setForm((currentValue) => ({ ...currentValue, episode_time_s: Math.max(Number(event.target.value), 0) }))} />
              </label>
              <label className="field">
                <span>采样帧率</span>
                <input value={form.fps} onChange={(event) => setForm((currentValue) => ({ ...currentValue, fps: Number(event.target.value) }))} />
              </label>
              <label className="field md:col-span-2">
                <span>相机帧率设置</span>
                <label className="mt-2 flex items-center gap-3 text-sm text-zinc-300">
                  <input
                    type="checkbox"
                    checked={form.force_camera_fps}
                    onChange={(event) => setForm((currentValue) => ({ ...currentValue, force_camera_fps: event.target.checked }))}
                  />
                  <span>强制按相机配置写入 FPS</span>
                </label>
              </label>
            </form>

            {!current && recordBlockedReason ? <StatusHint>{recordBlockedReason}</StatusHint> : null}

            <div className="grid gap-3 xl:grid-cols-3">
              {recordModeCards.map((item) => (
                <div
                  key={item.key}
                  className={`rounded-[20px] border p-4 ${item.key === 'wrist' ? 'border-lime-300/15 bg-lime-300/[0.07]' : 'border-white/10 bg-white/[0.03]'}`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="text-sm font-semibold text-zinc-100">{item.title}录制</p>
                      <p className="mt-1 text-xs text-zinc-500">{item.readyLabel}</p>
                    </div>
                    <span className={`rounded-full px-2.5 py-1 text-[11px] ${item.ready ? 'border border-lime-300/20 bg-lime-300/10 text-lime-100' : 'border border-white/10 bg-white/5 text-zinc-400'}`}>
                      {item.readyLabel}
                    </span>
                  </div>
                  <p className="mt-3 text-xs leading-5 text-zinc-400">{item.subtitle}</p>
                  <div className="mt-3 rounded-2xl border border-white/10 bg-black/20 px-3 py-3">
                    <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">输出数据集</p>
                    <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{item.dataset}</p>
                  </div>
                  <button
                    className="action-button mt-4 min-h-[48px] w-full"
                    type="button"
                    disabled={!!current || !!recordBlockedReason || !item.ready}
                    onClick={() => void handleStart(item.key)}
                  >
                    {current ? '录制运行中' : recordBlockedReason ? '串口占用中' : item.buttonLabel}
                  </button>
                </div>
              ))}
            </div>

            <div className="grid gap-3 xl:grid-cols-3">
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前任务</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedTaskLabel}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">采样参数</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{form.num_episodes} 集 / {form.fps} fps</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">单集时长</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{form.episode_time_s > 0 ? `${form.episode_time_s} 秒` : '手动保存/废弃'}</p>
              </div>
            </div>
          </div>
          </Section>

          <Section title="采集工作区" kicker="工作区" className="h-full overflow-hidden">
          <div className="flex h-full min-h-0 flex-col gap-4 overflow-hidden">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前状态</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{current ? statusLabel(current.status) : '空闲'}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">采集模式</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{formatRecordMode(recordControl?.record_mode)}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前阶段</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{formatRecordPhase(recordControl?.phase || 'idle')}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">集数进度</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{recordControl ? `${recordControl.recorded_episodes}/${recordControl.num_episodes}` : '--'}</p>
              </div>
            </div>

            <CameraPreviewSection gridClassName={previewGridClassName}>
              <CameraPreviewPanel title="腕部摄像头">
                {wristReady ? (
                  showWristPreview ? (
                    <>
                      <CameraPreviewImage
                        src={`${cameraPreviewStreamUrl({ role: autoPreviewWrist ? 'auto' : 'wrist' })}&t=${previewNonce}`}
                        alt="wrist preview"
                        fallback="当前无法打开腕部相机。"
                      />
                      {autoPreviewWrist ? (
                        <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                          录制共享画面
                        </div>
                      ) : (
                        <button
                          className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                          type="button"
                          onClick={() => void handleClosePreview('wrist')}
                        >
                          关闭预览
                        </button>
                      )}
                    </>
                  ) : (
                    <button
                      className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55 disabled:cursor-not-allowed disabled:text-zinc-600"
                      type="button"
                      disabled={!!current}
                      onClick={() => void handleOpenPreview('wrist')}
                    >
                      <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">
                        {current ? '录制任务准备中' : '点击预览'}
                      </span>
                    </button>
                  )
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-zinc-500">腕部相机未配置</div>
                )}
              </CameraPreviewPanel>

              <CameraPreviewPanel title="外部摄像头">
                {externalReady ? (
                  showExternalPreview ? (
                    <>
                      <CameraPreviewImage
                        src={`${cameraPreviewStreamUrl({ role: autoPreviewExternal ? 'auto' : 'external' })}&t=${previewNonce}`}
                        alt="external preview"
                        fallback="当前无法打开外部相机。"
                      />
                      {autoPreviewExternal ? (
                        <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                          录制共享画面
                        </div>
                      ) : (
                        <button
                          className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white transition hover:border-white/30 hover:bg-black/80"
                          type="button"
                          onClick={() => void handleClosePreview('external')}
                        >
                          关闭预览
                        </button>
                      )}
                    </>
                  ) : (
                    <button
                      className="flex h-full w-full items-center justify-center bg-zinc-950/40 text-sm text-zinc-300 transition hover:bg-zinc-950/55 disabled:cursor-not-allowed disabled:text-zinc-600"
                      type="button"
                      disabled={!!current}
                      onClick={() => void handleOpenPreview('external')}
                    >
                      <span className="rounded-full border border-white/10 bg-black/30 px-4 py-2">
                        {current ? '录制任务准备中' : '点击预览'}
                      </span>
                    </button>
                  )
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-zinc-500">外部相机未配置</div>
                )}
              </CameraPreviewPanel>
            </CameraPreviewSection>

            <div className="grid gap-3 xl:grid-cols-4">
              <button
                className={`${canStartEpisode ? 'action-button' : 'ghost-button'} py-3 text-sm`}
                type="button"
                onClick={() => void handleEpisodeAction('start')}
                disabled={!canStartEpisode}
              >
                开始当前
              </button>
              <button
                className={`${canDiscardEpisode ? 'ghost-button' : 'ghost-button'} py-3 text-sm`}
                type="button"
                onClick={() => void handleEpisodeAction('discard')}
                disabled={!canDiscardEpisode}
              >
                废弃当前
              </button>
              <button
                className={`${canSaveEpisode ? 'action-button' : 'ghost-button'} py-3 text-sm`}
                type="button"
                onClick={() => void handleEpisodeAction('save')}
                disabled={!canSaveEpisode}
              >
                保存当前
              </button>
              <button className="danger-button" type="button" onClick={() => void handleStop()} disabled={!current || current.status === 'stopping'}>
                {current?.status === 'stopping' ? '停止中...' : '停止录制'}
              </button>
            </div>

            <div className="grid gap-3 xl:grid-cols-2">
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">输入参数</p>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <div>
                    <p className="text-xs text-zinc-500">任务类别</p>
                    <p className="mt-1 text-sm font-semibold text-zinc-100">{selectedTaskLabel}</p>
                  </div>
                  <div>
                    <p className="text-xs text-zinc-500">数据集名称</p>
                    <p className="mt-1 text-sm font-semibold text-zinc-100">{form.dataset_name || '--'}</p>
                  </div>
                  <div>
                    <p className="text-xs text-zinc-500">采样帧率</p>
                    <p className="mt-1 text-sm font-semibold text-zinc-100">{form.fps} fps</p>
                  </div>
                  <div>
                    <p className="text-xs text-zinc-500">单集时长</p>
                    <p className="mt-1 text-sm font-semibold text-zinc-100">{form.episode_time_s > 0 ? `${form.episode_time_s} 秒` : '手动保存/废弃'}</p>
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前数据集</p>
                <p className="mt-3 break-all font-mono text-xs leading-6 text-zinc-300">{activeDatasetPath}</p>
                <div className="mt-4 grid gap-3 sm:grid-cols-2">
                  <div>
                    <p className="text-xs text-zinc-500">腕部输出</p>
                    <p className="mt-1 break-all font-mono text-[11px] text-zinc-400">
                      {displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, wristRepoId))}
                    </p>
                  </div>
                  <div>
                    <p className="text-xs text-zinc-500">外部输出</p>
                    <p className="mt-1 break-all font-mono text-[11px] text-zinc-400">
                      {displayProjectPath(joinRootPath(status?.data_root || defaultProductDataRoot, externalRepoId))}
                    </p>
                  </div>
                </div>
              </div>
            </div>

            {recordControl?.message ? (
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 text-sm text-zinc-300">
                {recordControl.message}
              </div>
            ) : null}
          </div>
          </Section>
        </div>
        <div className="lg:min-h-0 lg:flex-1">
          <JobConsole jobId={current?.id || sessionJobId('record') || undefined} maxLines={12} compact />
        </div>
      </div>
    </Layout>
  )
}

function TrainPage() {
  const { data: tasks } = usePolling<TaskClassRecord[]>(() => request('/api/tasks'), [], 6000)
  const { data: datasets, refresh: refreshDatasets } = usePolling<DatasetVersion[]>(() => request('/api/datasets'), [], 4000)
  const { data: models, refresh: refreshModels } = usePolling<ModelVersion[]>(() => request('/api/models'), [], 6000)
  const { data: status } = useSystemStatus(5000)
  const [form, setForm] = useState({ task_class: 'pick_and_place', dataset_repo_id: '', batch_size: 8, steps: 50000, policy_device: 'cuda' })
  const { data: jobs, refresh } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const [activeDatasetGroup, setActiveDatasetGroup] = useState<VisionCategory>('wrist')
  const [actionMessage, setActionMessage] = useState('')
  const [deletingDataset, setDeletingDataset] = useState(false)
  const current = jobs?.find((item) => item.kind === 'train' && isActiveJob(item))
  const syncJob = jobs?.find((item) => item.kind === 'sync' && isActiveJob(item))
  const trainBlockers = useMemo(() => conflictsForResources(['train'], jobs), [jobs])
  const trainBlockedReason = formatConflictReason(['train'], trainBlockers)
  const selectedDataset = useMemo(() => datasets?.find((item) => item.repo_id === form.dataset_repo_id) || null, [datasets, form.dataset_repo_id])
  const selectedTrainMode = selectedDataset?.train_mode || 'wrist_rgb_act'
  const trainArtifacts = useMemo(
    () =>
      buildTrainArtifacts(
        form.dataset_repo_id || 'local/pick_and_place_wrist_rgb',
        selectedTrainMode,
        selectedDataset?.vision_category || 'state_only',
        status?.output_root || defaultProductOutputRoot,
      ),
    [form.dataset_repo_id, selectedTrainMode, selectedDataset?.vision_category, status?.output_root],
  )
  const allDatasetGroups = useMemo(
    () =>
      visionCategoryConfigs.map((group) => ({
        ...group,
        items: (datasets || []).filter((item) => item.vision_category === group.key),
      })),
    [datasets],
  )
  const filteredDatasetGroups = useMemo(
    () =>
      visionCategoryConfigs.map((group) => ({
        ...group,
        items: (datasets || []).filter((item) => item.vision_category === group.key && item.task_class === form.task_class),
      })),
    [datasets, form.task_class],
  )
  const trainedDatasetModels = useMemo(() => {
    const entries = new Map<string, ModelVersion[]>()
    for (const item of datasets || []) {
      const artifacts = buildTrainArtifacts(item.repo_id, item.train_mode, item.vision_category)
      const matched = (models || []).filter((model) => model.policy_repo_id === artifacts.policyRepoId)
      entries.set(item.repo_id, matched)
    }
    return entries
  }, [datasets, models])
  const selectedDatasetModels = useMemo(() => (selectedDataset ? trainedDatasetModels.get(selectedDataset.repo_id) || [] : []), [selectedDataset, trainedDatasetModels])
  const selectedDatasetGroupKey = useMemo(
    () => (visionCategoryConfigs.some((group) => group.key === selectedDataset?.vision_category) ? (selectedDataset?.vision_category as VisionCategory) : null),
    [selectedDataset?.vision_category],
  )

  useEffect(() => {
    if (!tasks?.length) return
    if (tasks.some((item) => item.slug === form.task_class)) return
    setForm((currentValue) => ({ ...currentValue, task_class: tasks[0].slug }))
  }, [tasks, form.task_class])

  useEffect(() => {
    if (!datasets?.length) return
    if (
      form.dataset_repo_id &&
      datasets.some((item) => item.repo_id === form.dataset_repo_id && item.task_class === form.task_class)
    ) {
      return
    }
    const next = datasets.find((item) => item.task_class === form.task_class) || datasets[0]
    setForm((currentValue) => ({ ...currentValue, dataset_repo_id: next.repo_id, task_class: next.task_class }))
  }, [datasets, form.dataset_repo_id, form.task_class])

  useEffect(() => {
    if (selectedDatasetGroupKey && selectedDatasetGroupKey !== activeDatasetGroup) {
      setActiveDatasetGroup(selectedDatasetGroupKey)
    }
  }, [selectedDatasetGroupKey, activeDatasetGroup])

  const handleStart = async (event: FormEvent) => {
    event.preventDefault()
    if (!form.dataset_repo_id) return
    setActionMessage('')
    const result = await request<JobSummary>('/api/train/start', {
      method: 'POST',
      body: JSON.stringify({
        ...form,
        task_class: selectedDataset?.task_class || form.task_class,
        policy_repo_id: trainArtifacts.policyRepoId,
        output_dir: trainArtifacts.outputDir,
      }),
    })
    rememberSessionJob(result)
    await refresh()
  }

  const handleStop = async () => {
    if (!current?.id) return
    setActionMessage('')
    await request(`/api/jobs/${current.id}/stop`, { method: 'POST' })
    await refresh()
  }

  const handleSync = async (target: string, direction: string) => {
    setActionMessage('')
    try {
      await request('/api/system/sync', { method: 'POST', body: JSON.stringify({ target, direction }) })
      await refresh()
    } catch (e: any) {
      setActionMessage(`同步失败: ${e.message}`)
    }
  }

  const handleDeleteDataset = async () => {
    if (!selectedDataset || deletingDataset) return
    const confirmed = window.confirm(`确认删除数据集 ${shortRepoId(selectedDataset.repo_id)}？\n\n这会移除本地数据目录记录。`)
    if (!confirmed) return
    setDeletingDataset(true)
    setActionMessage('')
    try {
      await request(`/api/datasets/${selectedDataset.id}?repo_id=${encodeURIComponent(selectedDataset.repo_id)}`, {
        method: 'DELETE',
      })
      await Promise.all([refreshDatasets(), refreshModels()])
      setActionMessage(`已删除数据集 ${shortRepoId(selectedDataset.repo_id)}。`)
    } catch (error) {
      setActionMessage(error instanceof Error ? error.message : String(error))
    } finally {
      setDeletingDataset(false)
    }
  }

  return (
    <Layout>
      <div className="flex flex-col gap-6 lg:h-[calc(150vh-2rem)]">
        <div className="grid items-stretch gap-6 lg:min-h-0 lg:flex-[2] lg:grid-cols-[minmax(0,1.04fr)_minmax(360px,0.96fr)]">
          <Section title="数据选择" kicker="训练" className="h-full overflow-hidden">
          <div className="flex h-full min-h-0 flex-col gap-4 overflow-auto pr-1">
            <div className="grid gap-3 xl:grid-cols-[minmax(220px,1.15fr)_repeat(3,minmax(0,0.72fr))]">
              <label className="field">
                <span>任务类</span>
                <select value={form.task_class} onChange={(event) => setForm((currentValue) => ({ ...currentValue, task_class: event.target.value }))}>
                  {(tasks || []).map((task) => (
                    <option key={task.id} value={task.slug}>
                      {task.name}
                    </option>
                  ))}
                </select>
              </label>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">腕部数据</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{allDatasetGroups.find((item) => item.key === 'wrist')?.items.length || 0}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">外部数据</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{allDatasetGroups.find((item) => item.key === 'external')?.items.length || 0}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">双摄数据</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{allDatasetGroups.find((item) => item.key === 'dual')?.items.length || 0}</p>
              </div>
            </div>

            <div className="flex min-h-0 flex-1 flex-col gap-3">
              {filteredDatasetGroups.map((group) => {
                const isOpen = activeDatasetGroup === group.key
                return (
                  <div key={group.key} className={`rounded-[18px] border border-white/10 bg-white/[0.03] p-2.5 ${isOpen ? 'flex min-h-0 flex-1 flex-col' : ''}`}>
                    <button
                      type="button"
                      className="flex w-full items-center justify-between rounded-[14px] border border-white/10 bg-black/20 px-4 py-3 text-left"
                      onClick={() => setActiveDatasetGroup(group.key)}
                    >
                      <div>
                        <p className="text-sm font-semibold text-zinc-100">{group.title}数据</p>
                        <p className="mt-1 text-xs text-zinc-500">{group.items.length} 个</p>
                      </div>
                      <span className="rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs text-zinc-400">{isOpen ? '收起' : '展开'}</span>
                    </button>

                    {isOpen ? (
                      group.items.length ? (
                        <div className="mt-2 min-h-0 flex-1 overflow-auto pr-1">
                          <div className="grid content-start gap-2.5 md:grid-cols-2 2xl:grid-cols-3">
                            {group.items.map((item) => {
                              const selected = item.repo_id === form.dataset_repo_id
                              const trainedModels = trainedDatasetModels.get(item.repo_id) || []
                              return (
                                <button
                                  key={item.id}
                                  type="button"
                                  className={`rounded-[16px] border px-3.5 py-3 text-left transition ${
                                    selected
                                      ? 'border-lime-300/35 bg-lime-300/[0.08] shadow-[0_0_0_1px_rgba(163,230,53,0.08)]'
                                      : 'border-white/10 bg-black/20 hover:bg-white/[0.04]'
                                  }`}
                                  onClick={() => setForm((currentValue) => ({ ...currentValue, dataset_repo_id: item.repo_id, task_class: item.task_class }))}
                                >
                                  <div className="flex items-start justify-between gap-3">
                                    <p className="min-w-0 break-words text-sm font-semibold leading-5 text-zinc-100">{shortRepoId(item.repo_id)}</p>
                                    {trainedModels.length ? (
                                      <span className="rounded-full border border-lime-300/20 bg-lime-300/10 px-2.5 py-1 text-[11px] text-lime-100">已训 {trainedModels.length}</span>
                                    ) : null}
                                  </div>
                                  <p className="mt-2 text-[11px] text-zinc-400">{item.episode_count} 集 / {taskClassName(item.task_class, tasks)}</p>
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      ) : (
                        <div className="mt-2 rounded-[14px] border border-dashed border-white/10 bg-black/15 px-4 py-4 text-sm text-zinc-500">当前暂无这类训练数据。</div>
                      )
                    ) : null}
                  </div>
                )
              })}
            </div>
          </div>
          </Section>

          <Section title="训练工作区" kicker="工作区" className="h-full overflow-hidden">
          <div className="flex h-full min-h-0 flex-col gap-4 overflow-auto pr-1">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">当前状态</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{current ? '训练中' : '空闲'}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">任务类别</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedDataset ? taskClassName(selectedDataset.task_class, tasks) : taskClassName(form.task_class, tasks)}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">训练类型</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedDataset?.train_label || '--'}</p>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                <p className="text-[11px] uppercase tracking-[0.2em] text-zinc-500">已训练模型</p>
                <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedDatasetModels.length}</p>
              </div>
            </div>

            {selectedDataset ? (
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_auto] xl:items-start">
                  <div className="min-w-0">
                    <p className="break-words text-lg font-semibold leading-7 text-zinc-100">{shortRepoId(selectedDataset.repo_id)}</p>
                    <p className="mt-2 text-sm text-zinc-400">{datasetTrainSummary(selectedDataset)}</p>
                  </div>
                  <div className="flex flex-wrap gap-2 text-xs xl:flex-col xl:items-end">
                    <span className="rounded-full border border-white/10 bg-white/6 px-3 py-1 text-zinc-300">{visionCategoryLabel(selectedDataset.vision_category)}</span>
                    <span className="rounded-full border border-white/10 bg-white/6 px-3 py-1 text-zinc-300">{selectedDataset.episode_count} 集</span>
                    <span className={`rounded-full px-3 py-1 ${selectedDatasetModels.length ? 'border border-lime-300/20 bg-lime-300/10 text-lime-100' : 'border border-white/10 bg-white/6 text-zinc-300'}`}>
                      {selectedDatasetModels.length ? `已训练 ${selectedDatasetModels.length}` : '未训练'}
                    </span>
                  </div>
                </div>

                <div className="mt-4 grid gap-3 xl:grid-cols-2">
                  <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                    <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">数据集路径</p>
                    <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{displayProjectPath(selectedDataset.local_path)}</p>
                  </div>
                  <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3">
                    <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">模型 ID</p>
                    <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{trainArtifacts.policyRepoId}</p>
                  </div>
                  <div className="rounded-2xl border border-white/10 bg-black/20 px-4 py-3 xl:col-span-2">
                    <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">输出目录</p>
                    <p className="mt-2 break-all font-mono text-[11px] leading-5 text-zinc-300">{displayProjectPath(trainArtifacts.outputDir)}</p>
                  </div>
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-amber-300/20 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">
                当前还没有选中训练数据，请先从左侧三类数据中选择一份。
              </div>
            )}

            <form className="grid gap-4" onSubmit={handleStart}>
              <div className="grid gap-4 md:grid-cols-2">
                <label className="field">
                  <span>批大小</span>
                  <input value={form.batch_size} onChange={(event) => setForm((currentValue) => ({ ...currentValue, batch_size: Number(event.target.value) }))} />
                </label>
                <label className="field">
                  <span>训练步数</span>
                  <input value={form.steps} onChange={(event) => setForm((currentValue) => ({ ...currentValue, steps: Number(event.target.value) }))} />
                </label>
              </div>

              <div className="grid gap-3 xl:grid-cols-3">
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">训练设备</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">{form.policy_device}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">输入模态</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedDataset ? imageSourceText(selectedDataset.image_keys) : '--'}</p>
                </div>
                <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
                  <p className="text-[11px] uppercase tracking-[0.18em] text-zinc-500">训练摘要</p>
                  <p className="mt-2 text-sm font-semibold text-zinc-100">{selectedDataset ? datasetTrainSummary(selectedDataset) : '--'}</p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <button className="action-button" type="submit" disabled={!!trainBlockedReason || !selectedDataset || selectedDataset.train_mode === 'unsupported'}>
                  {trainBlockedReason ? '训练已运行' : selectedDataset ? `启动 ${selectedDataset.train_label}` : '启动训练'}
                </button>
                <button className="danger-button" type="button" onClick={() => void handleStop()} disabled={!current || current.status === 'stopping'}>
                  {current?.status === 'stopping' ? '停止中...' : '停止训练'}
                </button>
                <button className="ghost-button" type="button" onClick={() => void handleDeleteDataset()} disabled={!selectedDataset || !!current || deletingDataset}>
                  {deletingDataset ? '删除中...' : '删除数据'}
                </button>
              </div>
            </form>

            {!status?.is_orin && (
              <div className="flex items-center justify-end gap-3 px-1 mt-2">
                <button className="ghost-button px-4 py-2" type="button" onClick={() => void handleSync('data', 'pull')} disabled={!!syncJob}>
                  {syncJob ? '同步中...' : '从 Orin 拉取'}
                </button>
                <button className="ghost-button px-4 py-2" type="button" onClick={() => void handleSync('data', 'push')} disabled={!!syncJob}>
                  {syncJob ? '同步中...' : '同步到 Orin'}
                </button>
              </div>
            )}

            {actionMessage ? (
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3 text-sm text-zinc-200 mt-2">{actionMessage}</div>
            ) : null}
          </div>
          </Section>
        </div>

        <div className="lg:min-h-0 lg:flex-1">
          <JobConsole jobId={current?.id || sessionJobId('train') || undefined} maxLines={12} compact />
        </div>
      </div>
    </Layout>
  )
}

function TasksPage() {
  const { profile } = useDeviceProfile()
  const { data: tasks, refresh: refreshTasks } = usePolling<TaskClassRecord[]>(() => request('/api/tasks'), [], 6000)
  const { data: models, refresh: refreshModels } = usePolling<ModelVersion[]>(() => request('/api/models'), [], 6000)
  const { data: jobs } = usePolling<JobSummary[]>(() => request('/api/jobs'), [], 3000)
  const { data: status } = useSystemStatus(5000)
  const { data: previewStatus } = usePolling<CameraPreviewStatus>(() => request('/api/camera/preview/status'), [], 1200)
  const [form, setForm] = useState({ name: '', slug: '', description: '' })
  const [editingTaskId, setEditingTaskId] = useState<string>('')
  const [deletingModelId, setDeletingModelId] = useState<string>('')
  const [startingModelId, setStartingModelId] = useState<string>('')
  const [executeForm, setExecuteForm] = useState({ duration_s: 30, fps: 15, policy_device: 'cuda' })
  const [executeFpsTouched, setExecuteFpsTouched] = useState(false)
  const [taskClassFilter, setTaskClassFilter] = useState<string>('all')
  const [executePreviewNonce, setExecutePreviewNonce] = useState(() => Date.now())
  const [activeGroupKey, setActiveGroupKey] = useState<VisionCategory>('wrist')
  const [selectedModelId, setSelectedModelId] = useState<string>('')
  const filteredModels = useMemo(
    () => (models || []).filter((item) => taskClassFilter === 'all' || item.task_class === taskClassFilter),
    [models, taskClassFilter],
  )
  const preferredModel = useMemo(
    () => filteredModels.find((item) => item.pinned) || filteredModels[0] || null,
    [filteredModels],
  )
  const preferredExecuteFps = useMemo(() => {
    const value = preferredModel?.recommended_execute_fps
    return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null
  }, [preferredModel])

  useEffect(() => {
    if (executeFpsTouched || !preferredExecuteFps) return
    setExecuteForm((current) => (current.fps === preferredExecuteFps ? current : { ...current, fps: preferredExecuteFps }))
  }, [preferredExecuteFps, executeFpsTouched])

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault()
    await request(editingTaskId ? `/api/tasks/${encodeURIComponent(editingTaskId)}` : '/api/tasks', {
      method: editingTaskId ? 'PUT' : 'POST',
      body: JSON.stringify(editingTaskId ? { name: form.name, description: form.description } : form),
    })
    setEditingTaskId('')
    setForm({ name: '', slug: '', description: '' })
    await refreshTasks()
  }

  const handleEditTask = (task: TaskClassRecord) => {
    setEditingTaskId(task.id)
    setForm({ name: task.name, slug: task.slug, description: task.description })
  }

  const handleCancelEditTask = () => {
    setEditingTaskId('')
    setForm({ name: '', slug: '', description: '' })
  }

  const handlePin = async (modelId: string, taskClass: string) => {
    await request(`/api/models/${modelId}/pin?task_class=${encodeURIComponent(taskClass)}`, { method: 'POST' })
    await refreshModels()
  }

  const currentExecute = useMemo(() => jobs?.find((item) => item.kind === 'execute' && isActiveJob(item)) || null, [jobs])
  const syncJob = jobs?.find((item) => item.kind === 'sync' && isActiveJob(item))
  const wristReady = !!status?.wrist_camera?.camera_index_or_path && status?.wrist_camera?.camera_type !== 'none'
  const externalReady = !!status?.external_camera?.camera_index_or_path && status?.external_camera?.camera_type !== 'none'
  const executePreviewActive = !!currentExecute && !!previewStatus?.execute_active
  const executePreviewRoles = useMemo(() => previewStatus?.execute_roles || [], [previewStatus?.execute_roles])
  const showWristExecutePreview = executePreviewActive && executePreviewRoles.includes('wrist')
  const showExternalExecutePreview = executePreviewActive && executePreviewRoles.includes('external')
  const executeBlockers = useMemo(() => conflictsForResources(['serial'], jobs), [jobs])
  const otherSerialBlockers = useMemo(
    () => executeBlockers.filter((item) => item.kind !== 'execute'),
    [executeBlockers],
  )
  const otherSerialBlockedReason = formatConflictReason(['serial'], otherSerialBlockers)
  const modelDeleteBlockedReason = useMemo(() => {
    const active = activeJobs(jobs).filter((item) => item.kind === 'train' || item.kind === 'execute')
    if (!active.length) return ''
    return `当前存在运行中的训练或执行任务：${active.map((item) => item.title).join('、')}。请先停止任务后再删除模型。`
  }, [jobs])

  useEffect(() => {
    setExecutePreviewNonce(Date.now())
  }, [currentExecute?.id, previewStatus?.execute_active, previewStatus?.execute_run_mode, executePreviewRoles.join(',')])

  const handleDeleteModel = async (item: ModelVersion) => {
    if (modelDeleteBlockedReason) return
    const confirmed = window.confirm(`确认删除模型？\n\n${item.policy_repo_id}\n${item.output_dir}\n\n删除后不可恢复。`)
    if (!confirmed) return
    setDeletingModelId(item.id)
    try {
      await request(`/api/models/${encodeURIComponent(item.id)}`, { method: 'DELETE' })
      await refreshModels()
    } finally {
      setDeletingModelId('')
    }
  }

  const handleRunModel = async (item: ModelVersion) => {
    setStartingModelId(item.id)
    try {
      await stopCameraPreview()
      const executeFps =
        executeFpsTouched || !item.recommended_execute_fps || item.recommended_execute_fps <= 0
          ? executeForm.fps
          : item.recommended_execute_fps
      const result = await request<JobSummary>(`/api/models/${encodeURIComponent(item.id)}/execute`, {
        method: 'POST',
        body: JSON.stringify({
          ...executeForm,
          fps: executeFps,
          task: taskClassName(item.task_class, tasks),
        }),
      })
      rememberSessionJob(result)
    } finally {
      setStartingModelId('')
    }
  }

  const handleStopExecute = async () => {
    if (!currentExecute?.id) return
    await request(`/api/jobs/${currentExecute.id}/stop`, { method: 'POST' })
  }

  const handleSync = async (target: string, direction: string) => {
    try {
      await request('/api/system/sync', { method: 'POST', body: JSON.stringify({ target, direction }) })
    } catch (e: any) {
      alert(`同步失败: ${e.message}`)
    }
  }

  const categoryConfigs = visionCategoryConfigs.map((group) => ({
    ...group,
    title: `${group.title}模型`,
  }))

  const modelsByCategory = useMemo(
    () =>
      categoryConfigs.map((group) => ({
        ...group,
        items: (models || []).filter(
          (item) => item.vision_category === group.key && (taskClassFilter === 'all' || item.task_class === taskClassFilter),
        ),
      })),
    [models, taskClassFilter],
  )

  const extraModels = useMemo(
    () =>
      (models || []).filter(
        (item) =>
          !categoryConfigs.some((group) => group.key === item.vision_category) &&
          (taskClassFilter === 'all' || item.task_class === taskClassFilter),
      ),
    [models, taskClassFilter],
  )

  const activeGroup = useMemo(
    () => modelsByCategory.find((group) => group.key === activeGroupKey) || null,
    [modelsByCategory, activeGroupKey],
  )

  useEffect(() => {
    const groupExists = modelsByCategory.some((group) => group.key === activeGroupKey)
    if (groupExists) return
    const preferredGroupKey =
      preferredModel && modelsByCategory.some((group) => group.key === preferredModel.vision_category)
        ? (preferredModel.vision_category as VisionCategory)
        : null
    setActiveGroupKey(preferredGroupKey || modelsByCategory[0]?.key || 'wrist')
  }, [activeGroupKey, modelsByCategory, preferredModel])

  useEffect(() => {
    const activeIds = new Set((activeGroup?.items || []).map((item) => item.id))
    if (selectedModelId && activeIds.has(selectedModelId)) return
    const runningInGroup = activeGroup?.items.find((item) => currentExecute?.title.includes(item.policy_repo_id))
    const pinnedInGroup = activeGroup?.items.find((item) => item.pinned)
    const nextId = runningInGroup?.id || pinnedInGroup?.id || activeGroup?.items[0]?.id || extraModels[0]?.id || ''
    if (selectedModelId !== nextId) setSelectedModelId(nextId)
  }, [activeGroup, currentExecute?.title, extraModels, selectedModelId])

  const selectedModel = useMemo(
    () => (models || []).find((item) => item.id === selectedModelId) || null,
    [models, selectedModelId],
  )

  const selectedModelIsRunning = !!selectedModel && !!currentExecute?.title.includes(selectedModel.policy_repo_id)
  const selectedModelCanRun =
    !!selectedModel &&
    !currentExecute &&
    !otherSerialBlockedReason &&
    selectedModel.status === 'ready' &&
    selectedModel.run_mode !== 'unsupported' &&
    startingModelId !== selectedModel.id
  const selectedModelCanStop = !!selectedModelIsRunning && currentExecute?.status !== 'stopping'
  const selectedModelRunButtonText =
    !selectedModel
      ? '启动模型'
      : startingModelId === selectedModel.id
        ? '启动中...'
        : selectedModelIsRunning
          ? currentExecute?.status === 'stopping'
            ? '停止中...'
            : '停止模型'
          : selectedModel.run_mode === 'unsupported'
            ? '执行待接入'
            : '启动模型'
  const primaryGridClassName = workspacePrimaryGridClasses(profile.layoutVariant)
  const previewGridClassName = workspacePreviewGridClasses(profile.layoutVariant)
  return (
    <Layout>
      <div className="flex flex-col gap-6 lg:h-[calc(150vh-2rem)]">
        <div className={primaryGridClassName}>
          <Section title="模型选择" kicker="执行" actions={<button className="action-button" onClick={() => void refreshModels()}>刷新模型</button>} className="h-full overflow-hidden">
          <div className="flex h-full flex-col gap-4">
            <div className="grid gap-3 xl:grid-cols-[minmax(220px,1.15fr)_repeat(3,minmax(0,0.72fr))]">
              <label className="field rounded-[24px] border border-white/10 bg-white/5 p-4">
                <span>任务类别</span>
                <select value={taskClassFilter} onChange={(event) => setTaskClassFilter(event.target.value)}>
                  <option value="all">全部任务类</option>
                  {(tasks || []).map((task) => (
                    <option key={task.id} value={task.slug}>
                      {task.name}
                    </option>
                  ))}
                </select>
              </label>
              <Metric icon={<Camera size={16} />} label="腕部模型" value={String(modelsByCategory.find((item) => item.key === 'wrist')?.items.length || 0)} compact />
              <Metric icon={<Camera size={16} />} label="外部模型" value={String(modelsByCategory.find((item) => item.key === 'external')?.items.length || 0)} compact />
              <Metric icon={<Bot size={16} />} label="双摄模型" value={String(modelsByCategory.find((item) => item.key === 'dual')?.items.length || 0)} compact />
            </div>

            <div className="flex min-h-0 flex-1 flex-col gap-3">
              {modelsByCategory.map((group) => {
                const isOpen = activeGroupKey === group.key
                return (
                  <div
                    key={group.key}
                    className={`rounded-[18px] border p-2.5 ${
                      isOpen ? 'border-transparent bg-lime-300/[0.05] flex min-h-0 flex-1 flex-col' : 'border-transparent bg-black/10'
                    }`}
                  >
                    <button
                      type="button"
                      className={`flex w-full items-center justify-between gap-4 rounded-[14px] border px-3.5 py-2.5 text-left transition ${
                        isOpen
                          ? 'border-transparent bg-lime-300/[0.12] hover:bg-lime-300/[0.16]'
                          : 'border-white/[0.04] bg-black/35 hover:bg-black/45'
                      }`}
                      onClick={() => {
                        setActiveGroupKey(group.key)
                        if (group.items.length && !group.items.some((item) => item.id === selectedModelId)) {
                          setSelectedModelId(group.items[0].id)
                        }
                      }}
                    >
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-zinc-100">{group.title}</p>
                      </div>
                      <div className="flex shrink-0 items-center gap-3">
                        <span className={`rounded-full border px-2.5 py-1 text-[11px] ${isOpen ? 'border-lime-300/12 bg-lime-300/[0.1] text-lime-50' : 'border-white/[0.05] bg-black/40 text-zinc-400'}`}>{group.items.length} 个</span>
                        <span className={`rounded-full px-2.5 py-1 text-[11px] ${isOpen ? 'bg-lime-300/[0.16] text-lime-50' : 'bg-black/40 text-zinc-400'}`}>
                          {isOpen ? '已展开' : '展开'}
                        </span>
                      </div>
                    </button>

                    {isOpen ? (
                      group.items.length ? (
                        <div className="mt-2 min-h-0 flex-1 overflow-auto pr-1">
                          <div className="grid content-start gap-2.5 md:grid-cols-2 2xl:grid-cols-3">
                            {group.items.map((item) => {
                              const isSelected = selectedModelId === item.id
                              const isRunning = !!currentExecute?.title.includes(item.policy_repo_id)
                              return (
                                <button
                                  key={item.id}
                                  type="button"
                                  className={`rounded-[16px] border px-3.5 py-3 text-left transition ${
                                    isSelected
                                      ? 'border-lime-300/35 bg-lime-300/[0.08] shadow-[0_0_0_1px_rgba(163,230,53,0.08)]'
                                      : 'border-white/10 bg-black/20 hover:bg-white/[0.04]'
                                  }`}
                                  onClick={() => setSelectedModelId(item.id)}
                                >
                                  <div className="flex items-start justify-between gap-3">
                                    <p className="min-w-0 break-words text-sm font-semibold leading-5 text-zinc-100">{shortRepoId(item.policy_repo_id)}</p>
                                    {isRunning ? (
                                      <span className="rounded-full border border-lime-300/20 bg-lime-300/10 px-2.5 py-1 text-[11px] text-lime-100">运行中</span>
                                    ) : item.pinned ? (
                                      <span className="rounded-full border border-sky-300/20 bg-sky-300/10 px-2.5 py-1 text-[11px] text-sky-100">默认</span>
                                    ) : null}
                                  </div>
                                  <p className="mt-2 text-[11px] text-zinc-400">{visionCategoryLabel(item.vision_category)} / {taskClassName(item.task_class, tasks)}</p>
                                </button>
                              )
                            })}
                          </div>
                        </div>
                      ) : (
                        <div className="mt-2 rounded-[14px] border border-dashed border-white/10 bg-black/15 px-4 py-4 text-sm text-zinc-500">当前暂无这类模型。</div>
                      )
                    ) : null}
                  </div>
                )
              })}
            </div>
          </div>
          </Section>

          <Section title="执行工作区" kicker="工作区" className="h-full overflow-hidden">
          <div className="flex h-full min-h-0 flex-col gap-4 overflow-hidden">
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <WorkspaceStatCard label="当前状态" value={currentExecute ? statusLabel(currentExecute.status) : '空闲'} compact />
              <WorkspaceStatCard
                label="当前模型"
                value={selectedModel ? shortRepoId(selectedModel.policy_repo_id) : '待选择'}
                valueClassName={selectedModel ? 'truncate whitespace-nowrap text-sm' : ''}
                compact
              />
              <WorkspaceStatCard label="任务类别" value={selectedModel ? taskClassName(selectedModel.task_class, tasks) : '待选择'} compact />
              <WorkspaceStatCard
                label="预览状态"
                value={!currentExecute ? '待启动' : executePreviewActive ? '执行共享画面' : '共享流准备中'}
                compact
              />
            </div>

            {currentExecute && !selectedModelIsRunning ? <StatusHint>{`当前正在执行：${currentExecute.title}。如需切换模型、重新启动或删除模型，请先停止当前执行任务。`}</StatusHint> : null}
            {!currentExecute && otherSerialBlockedReason ? <StatusHint>{otherSerialBlockedReason}</StatusHint> : null}

            <CameraPreviewSection gridClassName={previewGridClassName}>
              <CameraPreviewPanel title="腕部摄像头">
                {wristReady ? (
                  showWristExecutePreview ? (
                    <>
                      <CameraPreviewImage
                        src={`${cameraPreviewStreamUrl({ role: 'wrist' })}&t=${executePreviewNonce}`}
                        alt="execute wrist preview"
                        fallback="当前无法打开腕部执行画面。"
                      />
                      <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                        执行实时预览
                      </div>
                    </>
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">
                      {currentExecute ? (executePreviewActive ? '本次执行未使用腕部相机' : '执行共享流准备中') : '启动执行后自动显示'}
                    </div>
                  )
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-zinc-500">腕部相机未配置</div>
                )}
              </CameraPreviewPanel>

              <CameraPreviewPanel title="外部摄像头">
                {externalReady ? (
                  showExternalExecutePreview ? (
                    <>
                      <CameraPreviewImage
                        src={`${cameraPreviewStreamUrl({ role: 'external' })}&t=${executePreviewNonce}`}
                        alt="execute external preview"
                        fallback="当前无法打开外部执行画面。"
                      />
                      <div className="absolute right-3 top-3 rounded-full border border-white/10 bg-black/60 px-3 py-1 text-xs text-white">
                        执行实时预览
                      </div>
                    </>
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-zinc-500">
                      {currentExecute ? (executePreviewActive ? '本次执行未使用外部相机' : '执行共享流准备中') : '启动执行后自动显示'}
                    </div>
                  )
                ) : (
                  <div className="flex h-full items-center justify-center text-sm text-zinc-500">外部相机未配置</div>
                )}
              </CameraPreviewPanel>
            </CameraPreviewSection>

            <div className="grid gap-2 xl:grid-cols-2">
              <label className="flex items-center justify-between gap-3 rounded-[14px] px-1 py-1">
                <span className="text-xs uppercase tracking-[0.22em] text-zinc-500">运行时长（秒）</span>
                <input
                  className="w-24 rounded-2xl border border-white/10 bg-black/35 px-3.5 py-2 text-right text-sm text-zinc-100 outline-none transition focus:border-lime-300/30 focus:ring-2 focus:ring-lime-300/10"
                  value={executeForm.duration_s}
                  onChange={(event) => setExecuteForm((current) => ({ ...current, duration_s: Number(event.target.value) }))}
                />
              </label>
              <label className="flex items-center justify-between gap-3 rounded-[14px] px-1 py-1">
                <span className="text-xs uppercase tracking-[0.22em] text-zinc-500">执行帧率</span>
                <input
                  className="w-24 rounded-2xl border border-white/10 bg-black/35 px-3.5 py-2 text-right text-sm text-zinc-100 outline-none transition focus:border-lime-300/30 focus:ring-2 focus:ring-lime-300/10"
                  value={executeForm.fps}
                  onChange={(event) => {
                    setExecuteFpsTouched(true)
                    setExecuteForm((current) => ({ ...current, fps: Number(event.target.value) }))
                  }}
                />
              </label>
            </div>

            <div className="min-h-[220px] rounded-[18px] border border-transparent bg-black/15 p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs uppercase tracking-[0.22em] text-zinc-500">模型详情</p>
                  <p className="mt-1.5 break-words text-sm font-semibold text-zinc-100">{selectedModel ? shortRepoId(selectedModel.policy_repo_id) : '尚未选择模型'}</p>
                </div>
                {selectedModel ? <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-zinc-300">{statusLabel(selectedModel.status)}</span> : null}
              </div>

              {selectedModel ? (
                <>
                  <div className="mt-2.5 grid gap-2 sm:grid-cols-3">
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">模型类型</p>
                      <p className="mt-0.5 truncate text-xs text-zinc-200">{visionCategoryLabel(selectedModel.vision_category)}</p>
                    </div>
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">任务类别</p>
                      <p className="mt-0.5 truncate text-xs text-zinc-300">{taskClassName(selectedModel.task_class, tasks)}</p>
                    </div>
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">执行建议</p>
                      <p className="mt-0.5 truncate text-xs text-sky-100">
                        {selectedModel.recommended_execute_fps ? `推荐 ${selectedModel.recommended_execute_fps} fps` : '按默认配置执行'}
                      </p>
                    </div>
                  </div>
                  <div className="mt-2.5 grid gap-2 rounded-[16px] border border-transparent bg-black/30 px-3 py-2">
                    <div className="min-w-0">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">模型标识</p>
                      <p className="mt-1 truncate whitespace-nowrap font-mono text-xs leading-4 text-zinc-400" title={selectedModel.policy_repo_id}>
                        {selectedModel.policy_repo_id}
                      </p>
                    </div>
                    <div className="min-w-0">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">输出目录</p>
                      <p className="mt-1 truncate whitespace-nowrap font-mono text-xs leading-4 text-zinc-400" title={displayProjectPath(selectedModel.output_dir)}>
                        {displayProjectPath(selectedModel.output_dir)}
                      </p>
                    </div>
                  </div>
                  <div className="mt-2.5 grid gap-2.5 sm:grid-cols-3">
                    <button
                      type="button"
                      className={`inline-flex w-full items-center justify-center rounded-2xl border px-3 py-2 text-xs font-medium transition ${
                        selectedModel.pinned
                          ? 'border-lime-300/25 bg-lime-300/10 text-lime-100 hover:bg-lime-300/14'
                          : 'border-white/10 bg-white/[0.03] text-zinc-200 hover:bg-white/[0.06]'
                      }`}
                      onClick={() => void handlePin(selectedModel.id, selectedModel.task_class)}
                    >
                      {selectedModel.pinned ? '已设为默认' : '设为默认'}
                    </button>
                    <button
                      type="button"
                      className={`inline-flex w-full items-center justify-center rounded-2xl px-3 py-2.5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500 ${
                        selectedModelIsRunning
                          ? 'border border-rose-300/18 bg-rose-400/[0.08] text-rose-100 hover:bg-rose-400/[0.12]'
                          : 'bg-lime-300 text-[#102000] hover:bg-lime-200'
                      }`}
                      onClick={() => void (selectedModelIsRunning ? handleStopExecute() : handleRunModel(selectedModel))}
                      disabled={selectedModelIsRunning ? !selectedModelCanStop : !selectedModelCanRun}
                    >
                      {selectedModelRunButtonText}
                    </button>
                    <button
                      type="button"
                      className="inline-flex w-full items-center justify-center rounded-2xl border border-rose-300/18 bg-rose-400/[0.08] px-3 py-2.5 text-sm font-medium text-rose-100 transition hover:bg-rose-400/[0.12] disabled:cursor-not-allowed disabled:opacity-50"
                      onClick={() => void handleDeleteModel(selectedModel)}
                      disabled={!!modelDeleteBlockedReason || deletingModelId === selectedModel.id}
                    >
                      {deletingModelId === selectedModel.id ? '删除中...' : '删除'}
                    </button>
                  </div>
                  {!currentExecute && modelDeleteBlockedReason ? <StatusHint>{modelDeleteBlockedReason}</StatusHint> : null}
                </>
              ) : (
                <>
                  <div className="mt-2.5 grid gap-2 sm:grid-cols-3">
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">模型类型</p>
                      <p className="mt-0.5 text-xs text-zinc-500">待选择</p>
                    </div>
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">任务类别</p>
                      <p className="mt-0.5 text-xs text-zinc-500">待选择</p>
                    </div>
                    <div className="rounded-[14px] bg-black/25 px-2.5 py-1.5">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">执行建议</p>
                      <p className="mt-0.5 text-xs text-zinc-500">待选择</p>
                    </div>
                  </div>
                  <div className="mt-2.5 grid gap-2 rounded-[16px] border border-transparent bg-black/30 px-3 py-2">
                    <div className="min-w-0">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">模型标识</p>
                      <p className="mt-1 text-xs leading-4 text-zinc-500">等待选择模型</p>
                    </div>
                    <div className="min-w-0">
                      <p className="text-[11px] uppercase tracking-[0.16em] text-zinc-500">输出目录</p>
                      <p className="mt-1 text-xs leading-4 text-zinc-500">等待选择模型</p>
                    </div>
                  </div>
                  <div className="mt-2.5 grid gap-2.5 sm:grid-cols-3">
                    <button type="button" className="inline-flex w-full items-center justify-center rounded-2xl border border-white/10 bg-white/[0.03] px-3 py-2 text-xs font-medium text-zinc-500 opacity-60" disabled>
                      设为默认
                    </button>
                    <button type="button" className="inline-flex w-full items-center justify-center rounded-2xl bg-zinc-800 px-3 py-2.5 text-sm font-semibold text-zinc-500 opacity-70" disabled>
                      启动模型
                    </button>
                    <button type="button" className="inline-flex w-full items-center justify-center rounded-2xl border border-white/10 bg-white/[0.03] px-3 py-2.5 text-sm font-medium text-zinc-500 opacity-60" disabled>
                      删除
                    </button>
                  </div>
                </>
              )}
            </div>

            {!status?.is_orin && (
              <div className="flex items-center justify-end gap-3 px-1 mt-2">
                <button className="ghost-button px-4 py-2" type="button" onClick={() => void handleSync('models', 'pull')} disabled={!!syncJob}>
                  {syncJob ? '同步中...' : '从 Orin 拉取'}
                </button>
                <button className="ghost-button px-4 py-2" type="button" onClick={() => void handleSync('models', 'push')} disabled={!!syncJob}>
                  {syncJob ? '同步中...' : '同步到 Orin'}
                </button>
              </div>
            )}
          </div>
          </Section>
        </div>

        <div className="grid items-stretch gap-6 lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.08fr)_minmax(360px,0.92fr)]">
          <JobConsole jobId={currentExecute?.id || sessionJobId('execute') || undefined} maxLines={12} compact />
          <Section title="任务类型" kicker="任务" className="h-full">
            <form className="grid gap-4 md:grid-cols-3" onSubmit={handleCreate}>
            <label className="field">
              <span>名称</span>
              <input value={form.name} onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))} />
            </label>
            <label className="field">
              <span>标识</span>
              <input value={form.slug} onChange={(event) => setForm((current) => ({ ...current, slug: event.target.value }))} readOnly={!!editingTaskId} />
            </label>
            <label className="field">
              <span>说明</span>
              <input value={form.description} onChange={(event) => setForm((current) => ({ ...current, description: event.target.value }))} />
            </label>
            <div className="flex gap-3 md:col-span-3">
              <button className="action-button" type="submit">{editingTaskId ? '保存修改' : '新增类型'}</button>
              {editingTaskId ? (
                <button className="ghost-button" type="button" onClick={() => handleCancelEditTask()}>
                  取消编辑
                </button>
              ) : null}
            </div>
          </form>
          <div className="mt-5 grid gap-3 md:grid-cols-2">
            {tasks?.length ? (
              tasks.map((task) => (
                <div key={task.id} className="rounded-2xl border border-white/10 bg-white/4 p-4">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="font-semibold text-zinc-100">{task.name}</p>
                      <p className="mt-1 font-mono text-xs text-zinc-500">{task.slug}</p>
                    </div>
                    <button className="ghost-button" type="button" onClick={() => handleEditTask(task)}>
                      编辑
                    </button>
                  </div>
                  <p className="mt-3 text-sm text-zinc-300">{task.description}</p>
                </div>
              ))
            ) : (
              <div className="empty-state">当前暂无任务类型。</div>
            )}
          </div>
          </Section>
        </div>
      </div>
    </Layout>
  )
}

function Metric({ icon, label, value, compact = false }: { icon: React.ReactNode; label: string; value: string; compact?: boolean }) {
  return (
    <div className="metric-card flex min-h-[110px] flex-col">
      <div
        className={
          compact
            ? 'flex items-center gap-2 text-[11px] uppercase tracking-[0.14em] text-zinc-500'
            : 'flex items-center gap-2 text-xs uppercase tracking-[0.28em] text-zinc-500'
        }
      >
        {icon}
        <span>{label}</span>
      </div>
      <p
        className={
          compact
            ? `mt-3 min-h-[2.5rem] break-words font-semibold leading-6 text-white ${
                value.includes('/dev/') ? 'font-mono text-[13px] md:text-[15px]' : 'text-base md:text-lg'
              }`
            : 'mt-3 min-h-[3rem] break-words text-xl font-semibold leading-8 text-white md:text-2xl'
        }
      >
        {value}
      </p>
    </div>
  )
}

export default function App() {
  return (
    <DeviceProfileProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<DeviceStatusPage />} />
          <Route path="/system" element={<DeviceStatusPage />} />
          <Route path="/teleop" element={<TeleopPage />} />
          <Route path="/record" element={<RecordPage />} />
          <Route path="/train" element={<TrainPage />} />
          <Route path="/tasks" element={<TasksPage />} />
        </Routes>
      </BrowserRouter>
    </DeviceProfileProvider>
  )
}
