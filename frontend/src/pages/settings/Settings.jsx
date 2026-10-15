/**
 * Settings — org-level configuration: CRM integration, LLM model, social connections,
 * and Pipeline Prospecting (v2): keywords, job sources, SMTP, automation thresholds.
 */
import { useEffect, useState } from "react";
import { useQuery, useMutation } from "@tanstack/react-query";
import toast from "react-hot-toast";
import {
  Save, Plug, Bot, Share2, Key, Radar, Search, Mail,
  SlidersHorizontal, Plus, Trash2, TestTube2, Check,
  AlertCircle, GripVertical, ToggleLeft, ToggleRight,
  Clock, Shield, Globe, Rss, Code, Webhook, Sparkles,
} from "lucide-react";

import { settingsApi, pipelineApi, getErrorMessage } from "@/api/axios";
import { Button } from "@/components/ui/Button";
import { Spinner } from "@/components/ui/Spinner";
import { Badge } from "@/components/ui/Badge";
import TagInput from "@/components/ui/TagInput";
import Modal from "@/components/ui/Modal";

/* ─── Constants ─── */

const GEMINI_MODELS = [
  { value: "gemini-3.6-flash",          label: "Gemini 3.6 Flash (rápido, recomendado)" },
  { value: "gemini-3.1-flash-lite",     label: "Gemini 3.1 Flash Lite (bajo coste)" },
  { value: "gemini-3.1-pro-preview",    label: "Gemini 3.1 Pro (razonamiento avanzado)" },
];

// RF-MKT-07 — brand guidelines applied automatically by every AI agent
const DEFAULT_BRAND = {
  enabled: true,
  tone: "",
  style: "",
  language: "es",
  allowedWords: [],
  forbiddenWords: [],
};

const SOURCE_TYPES = [
  { value: "api",     label: "API",        icon: Code,    color: "text-violet-600 bg-violet-50" },
  { value: "rss",     label: "RSS Feed",   icon: Rss,     color: "text-orange-600 bg-orange-50" },
  { value: "scraper", label: "Scraper",    icon: Globe,   color: "text-cyan-600 bg-cyan-50" },
  { value: "webhook", label: "Webhook",    icon: Webhook, color: "text-emerald-600 bg-emerald-50" },
];

const SCAN_FREQUENCIES = [
  { value: 6,  label: "Cada 6 horas" },
  { value: 12, label: "Cada 12 horas" },
  { value: 24, label: "Cada 24 horas (recomendado)" },
  { value: 48, label: "Cada 48 horas" },
  { value: 72, label: "Cada 72 horas" },
];

const DEFAULT_PIPELINE = {
  keywords: [],
  industries: [],
  excludedCompanies: [],
  sources: [],
  smtp: { host: "", port: 587, user: "", password: "", senderEmail: "", senderName: "" },
  automation: {
    autoSendThreshold: 80,
    maxEmailsPerDay: 50,
    scanFrequencyHours: 24,
    isActive: false,
  },
};

/* ─── Shared UI ─── */

const SECTION = ({ title, icon: Icon, description, badge, children }) => (
  <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-6">
    <div className="flex items-center justify-between mb-5 pb-4 border-b border-gray-100">
      <div className="flex items-center gap-2">
        <div className="w-8 h-8 rounded-lg bg-primary-50 flex items-center justify-center">
          <Icon size={16} className="text-primary-600" />
        </div>
        <div>
          <h2 className="text-base font-semibold text-gray-900">{title}</h2>
          {description && <p className="text-xs text-gray-400 mt-0.5">{description}</p>}
        </div>
      </div>
      {badge}
    </div>
    {children}
  </div>
);

const Field = ({ label, hint, children }) => (
  <div className="mb-4">
    <label className="block text-sm font-medium text-gray-700 mb-1">{label}</label>
    {hint && <p className="text-xs text-gray-400 mb-1.5">{hint}</p>}
    {children}
  </div>
);

const inputCls =
  "w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500";

/* ─── Source Card Sub-component ─── */

function SourceCard({ source, onEdit, onDelete, onTest }) {
  const typeMeta = SOURCE_TYPES.find((t) => t.value === source.source_type) || SOURCE_TYPES[0];
  const TypeIcon = typeMeta.icon;

  return (
    <div className="flex items-center justify-between p-4 rounded-xl border border-gray-100 bg-gray-50 group hover:border-primary-200 transition-colors">
      <div className="flex items-center gap-3 min-w-0">
        <div className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${typeMeta.color}`}>
          <TypeIcon size={16} />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-medium text-gray-800 truncate">{source.name}</p>
          <p className="text-xs text-gray-400 truncate">
            {source.source_type.toUpperCase()}
            {source.config?.base_url && ` · ${source.config.base_url}`}
            {source.config?.feed_url && ` · ${source.config.feed_url}`}
            {source.config?.url && ` · ${source.config.url}`}
          </p>
        </div>
      </div>
      <div className="flex items-center gap-1 shrink-0 opacity-0 group-hover:opacity-100 transition-opacity">
        <button
          onClick={() => onTest(source)}
          className="p-1.5 rounded-lg text-gray-400 hover:text-teal-600 hover:bg-teal-50 transition-colors"
          title="Probar conexión"
        >
          <TestTube2 size={14} />
        </button>
        <button
          onClick={() => onEdit(source)}
          className="p-1.5 rounded-lg text-gray-400 hover:text-primary-600 hover:bg-primary-50 transition-colors"
          title="Editar"
        >
          <SlidersHorizontal size={14} />
        </button>
        <button
          onClick={() => onDelete(source.id)}
          className="p-1.5 rounded-lg text-gray-400 hover:text-red-600 hover:bg-red-50 transition-colors"
          title="Eliminar"
        >
          <Trash2 size={14} />
        </button>
      </div>
    </div>
  );
}

/* ─── Source Form Modal ─── */

function SourceFormModal({ open, onClose, source, onSave }) {
  const isEdit = !!source?.id;
  const [form, setForm] = useState({
    name: "",
    source_type: "api",
    enabled: true,
    config: {},
    rate_limit: null,
  });

  useEffect(() => {
    if (source) setForm({ ...source });
    else setForm({ name: "", source_type: "api", enabled: true, config: {}, rate_limit: null });
  }, [source, open]);

  const upd = (field) => (e) => setForm((p) => ({ ...p, [field]: e.target.value }));
  const updConfig = (field) => (e) => setForm((p) => ({ ...p, config: { ...p.config, [field]: e.target.value } }));

  return (
    <Modal open={open} onClose={onClose} title={isEdit ? "Editar fuente" : "Nueva fuente"} maxWidth="lg">
      <div className="space-y-4">
        <Field label="Nombre" hint="Nombre descriptivo (ej. 'LinkedIn via RapidAPI')">
          <input className={inputCls} value={form.name} onChange={upd("name")} placeholder="LinkedIn via JSearch" />
        </Field>

        <Field label="Tipo de fuente">
          <div className="grid grid-cols-2 gap-2">
            {SOURCE_TYPES.map((t) => {
              const TIcon = t.icon;
              const selected = form.source_type === t.value;
              return (
                <button
                  key={t.value}
                  type="button"
                  onClick={() => setForm((p) => ({ ...p, source_type: t.value, config: {} }))}
                  className={`flex items-center gap-2 p-3 rounded-xl border text-sm font-medium transition-colors ${
                    selected
                      ? "border-primary-300 bg-primary-50 text-primary-700"
                      : "border-gray-200 bg-white text-gray-600 hover:border-gray-300"
                  }`}
                >
                  <TIcon size={16} />
                  {t.label}
                </button>
              );
            })}
          </div>
        </Field>

        {/* Dynamic config fields based on source_type */}
        {form.source_type === "api" && (
          <>
            <Field label="URL base de la API" hint="Ejemplo: https://jsearch.p.rapidapi.com">
              <input className={inputCls} value={form.config.base_url || ""} onChange={updConfig("base_url")} placeholder="https://jsearch.p.rapidapi.com" />
            </Field>
            <Field label="API Key">
              <div className="relative">
                <Key size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
                <input type="password" className={`${inputCls} pl-9`} value={form.config.api_key || ""} onChange={updConfig("api_key")} placeholder="••••••••••••" autoComplete="off" />
              </div>
            </Field>
            <Field label="Headers adicionales (JSON)" hint="Opcional. Ejemplo: {&quot;X-RapidAPI-Host&quot;: &quot;jsearch.p.rapidapi.com&quot;}">
              <textarea className={`${inputCls} h-20 font-mono text-xs`} value={form.config.headers_json || ""} onChange={updConfig("headers_json")} placeholder='{"X-RapidAPI-Host": "jsearch.p.rapidapi.com"}' />
            </Field>
            <Field label="Query template" hint="Plantilla de búsqueda con {keyword} como placeholder">
              <input className={inputCls} value={form.config.query_template || ""} onChange={updConfig("query_template")} placeholder="/search?query={keyword}&num_pages=1" />
            </Field>
          </>
        )}

        {form.source_type === "rss" && (
          <Field label="URL del RSS Feed" hint="URL del feed RSS o Atom de vacantes">
            <input className={inputCls} value={form.config.feed_url || ""} onChange={updConfig("feed_url")} placeholder="https://example.com/jobs.rss" />
          </Field>
        )}

        {form.source_type === "scraper" && (
          <>
            <Field label="URL a scrapear">
              <input className={inputCls} value={form.config.url || ""} onChange={updConfig("url")} placeholder="https://company.com/careers" />
            </Field>
            <Field label="Selector CSS — Título" hint="Selector CSS para extraer el título de la vacante">
              <input className={inputCls} value={form.config.selector_title || ""} onChange={updConfig("selector_title")} placeholder=".job-title, h2.position-name" />
            </Field>
            <Field label="Selector CSS — Empresa">
              <input className={inputCls} value={form.config.selector_company || ""} onChange={updConfig("selector_company")} placeholder=".company-name" />
            </Field>
            <Field label="Selector CSS — Descripción">
              <input className={inputCls} value={form.config.selector_description || ""} onChange={updConfig("selector_description")} placeholder=".job-description" />
            </Field>
            <Field label="Selector CSS — URL del posting">
              <input className={inputCls} value={form.config.selector_url || ""} onChange={updConfig("selector_url")} placeholder="a.job-link" />
            </Field>
          </>
        )}

        {form.source_type === "webhook" && (
          <div className="p-4 rounded-xl bg-teal-50 border border-teal-200">
            <p className="text-sm text-teal-800 font-medium mb-1">Endpoint del Webhook</p>
            <p className="text-xs text-teal-600 mb-2">
              Las fuentes externas enviarán datos a este endpoint. Se generará automáticamente al guardar.
            </p>
            {source?.config?.webhook_url ? (
              <code className="text-xs bg-white px-3 py-2 rounded-lg border border-teal-200 block text-teal-700 break-all">
                {source.config.webhook_url}
              </code>
            ) : (
              <p className="text-xs text-teal-500 italic">Se generará al guardar</p>
            )}
          </div>
        )}

        <Field label="Rate limit (peticiones/min)" hint="Dejar vacío para sin límite">
          <input type="number" min={1} className={inputCls} value={form.rate_limit || ""} onChange={(e) => setForm((p) => ({ ...p, rate_limit: e.target.value ? Number(e.target.value) : null }))} placeholder="60" />
        </Field>

        <div className="flex justify-end gap-2 pt-4 border-t border-gray-100">
          <Button variant="secondary" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" icon={<Save size={14} />} onClick={() => { onSave(form); onClose(); }}>
            {isEdit ? "Guardar cambios" : "Agregar fuente"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

/* ─── Main Settings Component ─── */

export default function Settings() {
  /* --- General settings state --- */
  const [form, setForm] = useState({
    llm: { model: "gemini-3.6-flash", temperature: 0.7, maxOutputTokens: 8192 },
    crm: { provider: "none", apiKey: "", baseUrl: "" },
    socialConnections: [],
    brand: DEFAULT_BRAND,
  });
  const [brandPrompt, setBrandPrompt] = useState("");

  /* --- Pipeline config state --- */
  const [pipeline, setPipeline] = useState(DEFAULT_PIPELINE);
  const [sourceModalOpen, setSourceModalOpen] = useState(false);
  const [editingSource, setEditingSource] = useState(null);
  const [smtpTestStatus, setSmtpTestStatus] = useState(null); // null | "testing" | "success" | "error"
  const [activeTab, setActiveTab] = useState("general"); // "general" | "pipeline"

  /* --- Queries --- */
  const { data, isLoading } = useQuery({
    queryKey: ["settings"],
    queryFn: () => settingsApi.get().then((r) => r.data),
  });

  const { data: pipelineData, isLoading: pipelineLoading } = useQuery({
    queryKey: ["pipeline-config"],
    queryFn: () => pipelineApi.getConfig().then((r) => r.data),
    retry: false,
  });

  useEffect(() => {
    if (data) setForm((prev) => ({ ...prev, ...data, brand: { ...DEFAULT_BRAND, ...(data.brand || {}) } }));
  }, [data]);

  useEffect(() => {
    if (pipelineData) setPipeline((prev) => ({ ...prev, ...pipelineData }));
  }, [pipelineData]);

  /* --- Mutations --- */
  const saveMut = useMutation({
    mutationFn: (d) => settingsApi.update(d),
    onSuccess: () => toast.success("Configuración general guardada"),
    onError: (err) => toast.error(getErrorMessage(err, "Error al guardar")),
  });

  const previewMut = useMutation({
    mutationFn: (d) => settingsApi.previewBrand(d).then((r) => r.data),
    onError: (err) => toast.error(getErrorMessage(err, "Error al probar las guidelines")),
  });

  const savePipelineMut = useMutation({
    mutationFn: (d) => pipelineApi.updateConfig(d),
    onSuccess: () => toast.success("Configuración del pipeline guardada"),
    onError: () => toast.error("Error al guardar pipeline"),
  });

  /* --- Helpers --- */
  const setBrand = (field, value) =>
    setForm((prev) => ({ ...prev, brand: { ...DEFAULT_BRAND, ...prev.brand, [field]: value } }));

  const upd = (section, field) => (e) =>
    setForm((prev) => ({ ...prev, [section]: { ...prev[section], [field]: e.target.value } }));

  const updPipeline = (field) => (val) =>
    setPipeline((prev) => ({ ...prev, [field]: val }));

  const updSmtp = (field) => (e) =>
    setPipeline((prev) => ({ ...prev, smtp: { ...prev.smtp, [field]: e.target.value } }));

  const updAutomation = (field) => (e) =>
    setPipeline((prev) => ({
      ...prev,
      automation: { ...prev.automation, [field]: typeof e === "object" ? e.target.value : e },
    }));

  const handleSourceSave = (sourceData) => {
    setPipeline((prev) => {
      const sources = [...prev.sources];
      if (sourceData.id) {
        const idx = sources.findIndex((s) => s.id === sourceData.id);
        if (idx >= 0) sources[idx] = sourceData;
      } else {
        sources.push({ ...sourceData, id: `src_${Date.now()}` });
      }
      return { ...prev, sources };
    });
  };

  const handleSourceDelete = (sourceId) => {
    setPipeline((prev) => ({
      ...prev,
      sources: prev.sources.filter((s) => s.id !== sourceId),
    }));
  };

  const handleTestSmtp = async () => {
    setSmtpTestStatus("testing");
    try {
      await pipelineApi.testSmtp(pipeline.smtp);
      setSmtpTestStatus("success");
      toast.success("Conexión SMTP exitosa");
    } catch {
      setSmtpTestStatus("error");
      toast.error("Error de conexión SMTP");
    }
    setTimeout(() => setSmtpTestStatus(null), 3000);
  };

  const handleTestSource = async (source) => {
    const tid = toast.loading("Probando conexión...");
    try {
      await pipelineApi.testSource(source);
      toast.success("Conexión exitosa", { id: tid });
    } catch {
      toast.error("Error de conexión", { id: tid });
    }
  };

  if (isLoading || pipelineLoading)
    return <div className="flex justify-center py-20"><Spinner /></div>;

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-6">
      {/* Header */}
      <div className="mb-2">
        <h1 className="text-2xl font-bold text-gray-900">Configuración</h1>
        <p className="text-sm text-gray-500 mt-0.5">
          Ajusta integraciones, modelo de IA y el pipeline de prospección
        </p>
      </div>

      {/* Tab navigation */}
      <div className="flex gap-1 p-1 bg-gray-100 rounded-xl">
        <button
          onClick={() => setActiveTab("general")}
          className={`flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium transition-colors ${
            activeTab === "general"
              ? "bg-white text-gray-900 shadow-sm"
              : "text-gray-500 hover:text-gray-700"
          }`}
        >
          <Bot size={16} />
          General
        </button>
        <button
          onClick={() => setActiveTab("pipeline")}
          className={`flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium transition-colors ${
            activeTab === "pipeline"
              ? "bg-white text-gray-900 shadow-sm"
              : "text-gray-500 hover:text-gray-700"
          }`}
        >
          <Radar size={16} />
          Pipeline de Prospección
          {pipeline.automation?.isActive && (
            <span className="w-2 h-2 rounded-full bg-green-500 animate-pulse" />
          )}
        </button>
      </div>

      {/* ════════════════════════════════════════════════════════ */}
      {/* TAB: General                                           */}
      {/* ════════════════════════════════════════════════════════ */}
      {activeTab === "general" && (
        <>
          {/* Brand guidelines — RF-MKT-07 */}
          <SECTION
            title="Guidelines de marca"
            icon={Sparkles}
            description="Tono, estilo y vocabulario que todos los agentes de IA aplican automáticamente"
            badge={
              <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer select-none">
                <input
                  type="checkbox"
                  className="accent-primary-600"
                  checked={form.brand?.enabled ?? true}
                  onChange={(e) => setBrand("enabled", e.target.checked)}
                />
                {(form.brand?.enabled ?? true) ? "Activas" : "Desactivadas"}
              </label>
            }
          >
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Field label="Tono de voz" hint="Cómo suena la marca. Ej: cercano, seguro y optimista; nunca agresivo.">
                <textarea
                  rows={3}
                  maxLength={500}
                  className={inputCls}
                  value={form.brand?.tone ?? ""}
                  onChange={(e) => setBrand("tone", e.target.value)}
                  placeholder="Ej: Cercano y experto, con energía urbana."
                />
              </Field>
              <Field label="Estilo de escritura" hint="Reglas de redacción. Ej: frases cortas, tutear al lector, ejemplos concretos.">
                <textarea
                  rows={3}
                  maxLength={1000}
                  className={inputCls}
                  value={form.brand?.style ?? ""}
                  onChange={(e) => setBrand("style", e.target.value)}
                  placeholder="Ej: Frases cortas, tutea al lector, evita tecnicismos."
                />
              </Field>
            </div>

            <Field label="Idioma del contenido" hint="Idioma por defecto de todo lo que genere la IA (las traducciones respetan su idioma destino).">
              <select className={inputCls} value={form.brand?.language ?? "es"} onChange={(e) => setBrand("language", e.target.value)}>
                <option value="es">Español</option>
                <option value="en">Inglés</option>
                <option value="pt">Portugués</option>
              </select>
            </Field>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Field label="Vocabulario de marca (permitido)" hint="Términos que la IA debe usar cuando corresponda. Enter o coma para añadir.">
                <TagInput
                  value={form.brand?.allowedWords ?? []}
                  onChange={(v) => setBrand("allowedWords", v)}
                  placeholder="Ej: drop, edición limitada…"
                  maxTags={50}
                />
              </Field>
              <Field label="Vocabulario prohibido" hint="La IA nunca los usa; se verifica automáticamente después de generar.">
                <TagInput
                  value={form.brand?.forbiddenWords ?? []}
                  onChange={(v) => setBrand("forbiddenWords", v)}
                  placeholder="Ej: barato, oferta…"
                  maxTags={50}
                />
              </Field>
            </div>

            {/* Live test */}
            <div className="mt-2 p-4 rounded-xl bg-gray-50 border border-gray-100">
              <p className="text-sm font-medium text-gray-700">Probar guidelines</p>
              <p className="text-xs text-gray-400 mb-3">
                Genera un texto de muestra con los lineamientos del formulario (no hace falta guardar antes).
              </p>
              <div className="flex gap-2">
                <input
                  className={inputCls}
                  maxLength={1000}
                  value={brandPrompt}
                  onChange={(e) => setBrandPrompt(e.target.value)}
                  placeholder="Ej: Escribe un post anunciando nuestras nuevas zapatillas (vacío = ejemplo genérico)"
                />
                <Button
                  variant="secondary"
                  loading={previewMut.isPending}
                  onClick={() => previewMut.mutate({ prompt: brandPrompt, brand: form.brand })}
                  icon={<TestTube2 size={16} />}
                >
                  Probar
                </Button>
              </div>

              {previewMut.data && (
                <div className="mt-4 space-y-3">
                  <div className="p-3 rounded-lg bg-white border border-gray-200 text-sm text-gray-800 whitespace-pre-wrap">
                    {previewMut.data.text}
                  </div>
                  <div className="flex flex-wrap gap-2 text-xs">
                    {(previewMut.data.forbiddenFound ?? []).length === 0 ? (
                      <span className="px-2 py-1 rounded-full bg-green-100 text-green-700 font-medium">
                        ✓ Sin palabras prohibidas
                      </span>
                    ) : (
                      <span className="px-2 py-1 rounded-full bg-red-100 text-red-700 font-medium">
                        Contiene: {previewMut.data.forbiddenFound.join(", ")}
                      </span>
                    )}
                    {(previewMut.data.autoCorrected ?? []).length > 0 && (
                      <span className="px-2 py-1 rounded-full bg-amber-100 text-amber-700 font-medium">
                        Corregido automáticamente: {previewMut.data.autoCorrected.join(", ")}
                      </span>
                    )}
                  </div>
                  <details className="text-xs text-gray-500">
                    <summary className="cursor-pointer select-none">Ver instrucciones que recibe la IA</summary>
                    <pre className="mt-2 p-3 bg-white border border-gray-200 rounded-lg whitespace-pre-wrap font-mono">
                      {previewMut.data.appliedGuidelines}
                    </pre>
                  </details>
                </div>
              )}
            </div>
          </SECTION>

          {/* LLM Settings */}
          <SECTION title="Modelo de IA (Gemini)" icon={Bot}>
            <Field label="Modelo" hint="El modelo de Gemini que se usará para generar todo el contenido.">
              <select className={inputCls} value={form.llm?.model} onChange={upd("llm", "model")}>
                {GEMINI_MODELS.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
            </Field>
            <div className="grid grid-cols-2 gap-4">
              <Field label="Temperatura" hint="0 = determinista, 1 = creativo">
                <input type="number" min={0} max={1} step={0.05} className={inputCls} value={form.llm?.temperature ?? 0.7} onChange={upd("llm", "temperature")} />
              </Field>
              <Field label="Tokens de salida máximos">
                <input type="number" min={1024} max={65536} step={1024} className={inputCls} value={form.llm?.maxOutputTokens ?? 8192} onChange={upd("llm", "maxOutputTokens")} />
              </Field>
            </div>
          </SECTION>

          {/* CRM Integration */}
          <SECTION title="Integración CRM" icon={Plug}>
            <Field label="Proveedor CRM">
              <select className={inputCls} value={form.crm?.provider ?? "none"} onChange={upd("crm", "provider")}>
                <option value="none">Sin CRM</option>
                <option value="hubspot">HubSpot</option>
                <option value="salesforce">Salesforce</option>
                <option value="pipedrive">Pipedrive</option>
                <option value="custom">API personalizada</option>
              </select>
            </Field>
            {form.crm?.provider !== "none" && (
              <>
                <Field label="API Key" hint="La clave se almacena cifrada.">
                  <div className="relative">
                    <Key size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
                    <input type="password" className={`${inputCls} pl-9`} value={form.crm?.apiKey ?? ""} onChange={upd("crm", "apiKey")} placeholder="••••••••••••" autoComplete="off" />
                  </div>
                </Field>
                {form.crm?.provider === "custom" && (
                  <Field label="URL base de la API">
                    <input className={inputCls} value={form.crm?.baseUrl ?? ""} onChange={upd("crm", "baseUrl")} placeholder="https://api.mi-crm.com/v1" />
                  </Field>
                )}
              </>
            )}
          </SECTION>

          {/* Social Connections */}
          <SECTION title="Conexiones sociales" icon={Share2}>
            <p className="text-sm text-gray-500 mb-4">
              Conecta tus redes para publicar contenido directamente desde la plataforma.
            </p>
            <div className="space-y-3">
              {[
                { id: "linkedin", label: "LinkedIn", color: "bg-blue-600" },
                { id: "twitter",  label: "Twitter / X", color: "bg-black" },
                { id: "instagram", label: "Instagram", color: "bg-pink-500" },
              ].map((net) => {
                const connected = (form.socialConnections ?? []).includes(net.id);
                return (
                  <div key={net.id} className="flex items-center justify-between p-3 rounded-xl border border-gray-100 bg-gray-50">
                    <div className="flex items-center gap-3">
                      <div className={`w-6 h-6 rounded ${net.color}`} />
                      <span className="text-sm font-medium text-gray-700">{net.label}</span>
                    </div>
                    <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${
                      connected ? "bg-green-100 text-green-700" : "bg-gray-100 text-gray-400"
                    }`}>
                      {connected ? "Conectado" : "No conectado"}
                    </span>
                  </div>
                );
              })}
              <p className="text-xs text-gray-400 mt-2">
                La autenticación OAuth se completará en el siguiente sprint.
              </p>
            </div>
          </SECTION>

          {/* Save General */}
          <div className="flex justify-end">
            <Button variant="primary" size="lg" loading={saveMut.isPending} onClick={() => saveMut.mutate(form)} icon={<Save size={16} />}>
              Guardar configuración
            </Button>
          </div>
        </>
      )}

      {/* ════════════════════════════════════════════════════════ */}
      {/* TAB: Pipeline de Prospección                           */}
      {/* ════════════════════════════════════════════════════════ */}
      {activeTab === "pipeline" && (
        <>
          {/* Pipeline On/Off + Status Banner */}
          <div className={`flex items-center justify-between p-4 rounded-2xl border ${
            pipeline.automation?.isActive
              ? "border-green-200 bg-green-50"
              : "border-gray-200 bg-gray-50"
          }`}>
            <div className="flex items-center gap-3">
              <Radar size={20} className={pipeline.automation?.isActive ? "text-green-600" : "text-gray-400"} />
              <div>
                <p className="text-sm font-semibold text-gray-900">
                  Pipeline de Prospección
                </p>
                <p className="text-xs text-gray-500">
                  {pipeline.automation?.isActive
                    ? "Activo — escaneando cada " + (pipeline.automation?.scanFrequencyHours || 24) + " horas"
                    : "Inactivo — actívalo para iniciar la prospección automática"
                  }
                </p>
              </div>
            </div>
            <button
              onClick={() =>
                setPipeline((prev) => ({
                  ...prev,
                  automation: { ...prev.automation, isActive: !prev.automation.isActive },
                }))
              }
              className="p-1 rounded-lg transition-colors"
              title={pipeline.automation?.isActive ? "Desactivar" : "Activar"}
            >
              {pipeline.automation?.isActive ? (
                <ToggleRight size={32} className="text-green-600" />
              ) : (
                <ToggleLeft size={32} className="text-gray-400" />
              )}
            </button>
          </div>

          {/* ── Keywords & Industries ── */}
          <SECTION
            title="Especialización y Keywords"
            icon={Search}
            description="Define los servicios y sectores donde NoonDalton busca oportunidades"
          >
            <Field label="Keywords de especialización" hint="Palabras clave que definen los servicios de NoonDalton. Presiona Enter o coma para agregar.">
              <TagInput
                value={pipeline.keywords}
                onChange={updPipeline("keywords")}
                placeholder="BPO, outsourcing, data entry, back office…"
                maxTags={30}
              />
            </Field>

            <Field label="Industrias objetivo" hint="Sectores donde buscar leads. Dejar vacío para buscar en todas.">
              <TagInput
                value={pipeline.industries}
                onChange={updPipeline("industries")}
                placeholder="finanzas, salud, retail, tecnología…"
                maxTags={15}
              />
            </Field>

            <Field label="Empresas excluidas" hint="Competidores u organizaciones que no deben aparecer como leads.">
              <TagInput
                value={pipeline.excludedCompanies}
                onChange={updPipeline("excludedCompanies")}
                placeholder="Acme Corp, Competitor Inc…"
                maxTags={50}
              />
            </Field>
          </SECTION>

          {/* ── Job Sources ── */}
          <SECTION
            title="Fuentes de Vacantes"
            icon={Globe}
            description="Configura de dónde se obtienen las publicaciones de empleo"
            badge={
              <Button
                variant="primary"
                size="sm"
                icon={<Plus size={14} />}
                onClick={() => { setEditingSource(null); setSourceModalOpen(true); }}
              >
                Agregar fuente
              </Button>
            }
          >
            {pipeline.sources.length === 0 ? (
              <div className="text-center py-8">
                <Globe size={32} className="mx-auto text-gray-300 mb-2" />
                <p className="text-sm text-gray-500 mb-1">No hay fuentes configuradas</p>
                <p className="text-xs text-gray-400">Agrega APIs de job boards, RSS feeds o scrapers para empezar</p>
              </div>
            ) : (
              <div className="space-y-2">
                {pipeline.sources.map((source) => (
                  <SourceCard
                    key={source.id}
                    source={source}
                    onEdit={(s) => { setEditingSource(s); setSourceModalOpen(true); }}
                    onDelete={handleSourceDelete}
                    onTest={handleTestSource}
                  />
                ))}
              </div>
            )}
          </SECTION>

          {/* ── SMTP Configuration ── */}
          <SECTION title="Configuración SMTP" icon={Mail} description="Servidor de correo para enviar emails de prospección">
            <div className="grid grid-cols-2 gap-4">
              <Field label="Servidor SMTP">
                <input className={inputCls} value={pipeline.smtp?.host || ""} onChange={updSmtp("host")} placeholder="smtp.gmail.com" />
              </Field>
              <Field label="Puerto">
                <input type="number" className={inputCls} value={pipeline.smtp?.port || 587} onChange={updSmtp("port")} placeholder="587" />
              </Field>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <Field label="Usuario SMTP">
                <input className={inputCls} value={pipeline.smtp?.user || ""} onChange={updSmtp("user")} placeholder="tu@email.com" />
              </Field>
              <Field label="Contraseña SMTP">
                <div className="relative">
                  <Key size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
                  <input type="password" className={`${inputCls} pl-9`} value={pipeline.smtp?.password || ""} onChange={updSmtp("password")} placeholder="••••••••••••" autoComplete="off" />
                </div>
              </Field>
            </div>

            <div className="grid grid-cols-2 gap-4">
              <Field label="Email del remitente" hint="Dirección que aparecerá como remitente">
                <input type="email" className={inputCls} value={pipeline.smtp?.senderEmail || ""} onChange={updSmtp("senderEmail")} placeholder="ventas@noondalton.com" />
              </Field>
              <Field label="Nombre del remitente">
                <input className={inputCls} value={pipeline.smtp?.senderName || ""} onChange={updSmtp("senderName")} placeholder="NoonDalton Sales" />
              </Field>
            </div>

            <div className="flex justify-end mt-2">
              <Button
                variant="secondary"
                size="sm"
                icon={
                  smtpTestStatus === "testing" ? null :
                  smtpTestStatus === "success" ? <Check size={14} className="text-green-600" /> :
                  smtpTestStatus === "error" ? <AlertCircle size={14} className="text-red-600" /> :
                  <TestTube2 size={14} />
                }
                loading={smtpTestStatus === "testing"}
                onClick={handleTestSmtp}
                disabled={!pipeline.smtp?.host || !pipeline.smtp?.user}
              >
                {smtpTestStatus === "success" ? "Conexión exitosa" :
                 smtpTestStatus === "error" ? "Error de conexión" :
                 "Probar conexión"}
              </Button>
            </div>
          </SECTION>

          {/* ── Automation Thresholds ── */}
          <SECTION title="Automatización" icon={SlidersHorizontal} description="Controla el nivel de automatización del pipeline">
            <Field label={`Umbral de auto-aprobación: ${pipeline.automation?.autoSendThreshold || 80}%`} hint="Los emails con un confidence score igual o superior a este porcentaje se enviarán automáticamente. El resto irá a la cola de revisión.">
              <div className="flex items-center gap-4">
                <input
                  type="range"
                  min={50}
                  max={100}
                  step={5}
                  className="flex-1 h-2 bg-gray-200 rounded-lg appearance-none cursor-pointer accent-primary-600"
                  value={pipeline.automation?.autoSendThreshold || 80}
                  onChange={(e) =>
                    setPipeline((prev) => ({
                      ...prev,
                      automation: { ...prev.automation, autoSendThreshold: Number(e.target.value) },
                    }))
                  }
                />
                <span className="w-14 text-center text-sm font-semibold text-primary-700 bg-primary-50 px-2 py-1 rounded-lg">
                  {pipeline.automation?.autoSendThreshold || 80}%
                </span>
              </div>
              <div className="flex justify-between mt-1 px-1">
                <span className="text-xs text-gray-400">Más revisión manual</span>
                <span className="text-xs text-gray-400">Más automatización</span>
              </div>
            </Field>

            <div className="grid grid-cols-2 gap-4">
              <Field label="Emails máximos por día" hint="Límite diario de envíos para evitar spam">
                <input
                  type="number"
                  min={1}
                  max={500}
                  className={inputCls}
                  value={pipeline.automation?.maxEmailsPerDay || 50}
                  onChange={(e) =>
                    setPipeline((prev) => ({
                      ...prev,
                      automation: { ...prev.automation, maxEmailsPerDay: Number(e.target.value) },
                    }))
                  }
                />
              </Field>
              <Field label="Frecuencia de escaneo" hint="Cada cuánto se ejecuta el pipeline automáticamente">
                <select
                  className={inputCls}
                  value={pipeline.automation?.scanFrequencyHours || 24}
                  onChange={(e) =>
                    setPipeline((prev) => ({
                      ...prev,
                      automation: { ...prev.automation, scanFrequencyHours: Number(e.target.value) },
                    }))
                  }
                >
                  {SCAN_FREQUENCIES.map((f) => (
                    <option key={f.value} value={f.value}>{f.label}</option>
                  ))}
                </select>
              </Field>
            </div>

            {/* Summary box */}
            <div className="mt-4 p-4 rounded-xl bg-blue-50 border border-blue-100">
              <p className="text-sm text-blue-800 font-medium mb-2">Resumen de automatización</p>
              <ul className="space-y-1.5 text-xs text-blue-700">
                <li className="flex items-center gap-2">
                  <Clock size={12} />
                  Escaneo cada <strong>{pipeline.automation?.scanFrequencyHours || 24}h</strong> en {pipeline.sources.length} fuente{pipeline.sources.length !== 1 && "s"}
                </li>
                <li className="flex items-center gap-2">
                  <Shield size={12} />
                  Auto-envío si confidence ≥ <strong>{pipeline.automation?.autoSendThreshold || 80}%</strong>, revisión manual si menor
                </li>
                <li className="flex items-center gap-2">
                  <Mail size={12} />
                  Máximo <strong>{pipeline.automation?.maxEmailsPerDay || 50}</strong> emails por día
                </li>
                <li className="flex items-center gap-2">
                  <Search size={12} />
                  Buscando en <strong>{pipeline.keywords.length}</strong> keyword{pipeline.keywords.length !== 1 && "s"} y <strong>{pipeline.industries.length || "todas las"}</strong> industria{pipeline.industries.length !== 1 && "s"}
                </li>
              </ul>
            </div>
          </SECTION>

          {/* Save Pipeline */}
          <div className="flex justify-end">
            <Button variant="primary" size="lg" loading={savePipelineMut.isPending} onClick={() => savePipelineMut.mutate(pipeline)} icon={<Save size={16} />}>
              Guardar pipeline
            </Button>
          </div>
        </>
      )}

      {/* Source Form Modal */}
      <SourceFormModal
        open={sourceModalOpen}
        onClose={() => setSourceModalOpen(false)}
        source={editingSource}
        onSave={handleSourceSave}
      />
    </div>
  );
}
