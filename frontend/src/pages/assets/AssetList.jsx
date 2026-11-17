/**
 * AssetList — marketing content hub (RF-MKT-01).
 *
 *   - Generate drafts with a specialised AI agent per type: blog article,
 *     newsletter, one-pager, whitepaper, social posts (and infographic data),
 *     from a free brief (topic + keywords + instructions) or from a book.
 *   - Preview every asset, download it as PDF, delete it.
 */
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { es } from "date-fns/locale";
import toast from "react-hot-toast";
import clsx from "clsx";
import {
  FileText, Download, Trash2, Wand2, Image, Share2, Layers, Loader2, Plus,
  Newspaper, Mail, Eye, Copy, AlertCircle, BookOpen, Lightbulb, Pencil,
} from "lucide-react";

import { assetsApi, booksApi, getErrorMessage, getBlobErrorMessage } from "@/api/axios";
import { useJobPolling } from "@/hooks/useJobPolling";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import { Spinner } from "@/components/ui/Spinner";
import Modal from "@/components/ui/Modal";
import TagInput from "@/components/ui/TagInput";
import ReviewBar, { ReviewBadge } from "@/components/review/ReviewBar";
import SeoPanel from "@/components/seo/SeoPanel";
import { DocumentEditor, PostsEditor } from "./AssetEditors";
import { PREVIEW_CSP_META } from "@/lib/previewCsp";

// ── Types ─────────────────────────────────────────────────────────────────────
// `brief`: can be generated from a free brief (not only from a book).
const ASSET_TYPES = {
  article:     { label: "Artículo de blog", icon: Newspaper, color: "text-sky-600 bg-sky-50",       brief: true,  hint: "900–1300 palabras, SEO con tus palabras clave" },
  newsletter:  { label: "Newsletter",       icon: Mail,      color: "text-violet-600 bg-violet-50", brief: true,  hint: "Asunto, preheader, 2–3 bloques y un CTA" },
  one_pager:   { label: "One-Pager",        icon: FileText,  color: "text-indigo-500 bg-indigo-50", brief: true,  hint: "Ficha de una página: reto, solución, beneficios" },
  whitepaper:  { label: "Whitepaper",       icon: Layers,    color: "text-teal-500 bg-teal-50",     brief: true,  hint: "1500–2000 palabras: análisis y marco recomendado" },
  social_post: { label: "Social Posts",     icon: Share2,    color: "text-pink-500 bg-pink-50",     brief: true,  hint: "Un post adaptado a cada red" },
  infographic: { label: "Infografía",       icon: Image,     color: "text-amber-500 bg-amber-50",   brief: false, hint: "Datos estructurados para una infografía (desde un libro)" },
};
const DOCUMENT_TYPES = ["article", "newsletter", "one_pager", "whitepaper"];
const LANGUAGES = ["Español", "English", "Português", "Français", "Deutsch", "Italiano"];
const TONES = [
  { value: "professional", label: "Profesional" },
  { value: "conversational", label: "Cercano" },
  { value: "persuasive", label: "Persuasivo" },
  { value: "technical", label: "Técnico" },
];
const PLATFORMS = [
  { value: "linkedin", label: "LinkedIn" },
  { value: "twitter", label: "X / Twitter" },
  { value: "facebook", label: "Facebook" },
  { value: "instagram", label: "Instagram" },
];
const STATUS_LABEL = { pending: "En cola", generating: "Generando", ready: "Listo", error: "Error" };
const STATUS_VARIANT = { pending: "pending", generating: "pending", ready: "generated", error: "error" };

const inputCls =
  "w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500";
const Label = ({ children, hint }) => (
  <label className="block text-sm font-medium text-gray-700 mb-1">
    {children}
    {hint && <span className="ml-1 text-gray-400 font-normal">{hint}</span>}
  </label>
);

const fileSlug = (title) =>
  (title || "asset")
    .normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "").toLowerCase().slice(0, 80) || "asset";

// ── Generate modal ────────────────────────────────────────────────────────────
function GenerateModal({ open, onClose, onGenerated }) {
  const [assetType, setAssetType] = useState("article");
  const [source, setSource] = useState("brief"); // "brief" | "book"
  const [topic, setTopic] = useState("");
  const [keywords, setKeywords] = useState([]);
  const [brief, setBrief] = useState("");
  const [audience, setAudience] = useState("");
  const [selectedBook, setSelectedBook] = useState("");
  const [language, setLanguage] = useState("Español");
  const [tone, setTone] = useState("professional");
  const [platforms, setPlatforms] = useState(["linkedin", "twitter", "instagram"]);
  const [jobId, setJobId] = useState(null);
  const [isStarting, setIsStarting] = useState(false);
  const [error, setError] = useState("");

  const cfg = ASSET_TYPES[assetType];
  const effectiveSource = cfg.brief ? source : "book";

  const { data: books = [], isLoading: loadingBooks } = useQuery({
    queryKey: ["books-for-assets"],
    // GET /books answers { data: [...], total } (it used to read `.items` → empty selector).
    queryFn: () => booksApi.list({ limit: 100 }).then((r) => r.data?.data ?? r.data?.items ?? []),
    enabled: open,
  });

  const busy = isStarting || Boolean(jobId);

  useJobPolling(jobId, {
    onComplete: () => {
      setJobId(null);
      setIsStarting(false);
      toast.success(`${cfg.label} generado`);
      onGenerated();
      onClose();
    },
    onError: (err) => {
      setError(`La generación falló: ${err ?? "error desconocido"}`);
      setJobId(null);
      setIsStarting(false);
      onGenerated();
    },
  });

  const validate = () => {
    if (effectiveSource === "book") return selectedBook ? "" : "Selecciona un libro.";
    if (topic.trim().length < 3) return "Escribe el tema (mínimo 3 caracteres).";
    if (assetType === "social_post" && platforms.length === 0) return "Elige al menos una red social.";
    return "";
  };

  const generate = async () => {
    const problem = validate();
    setError(problem);
    if (problem) return;
    setIsStarting(true);
    try {
      let res;
      if (assetType === "infographic") {
        res = await assetsApi.generateInfographic(selectedBook, { language });
      } else {
        res = await assetsApi.generate({
          type: assetType,
          language,
          tone,
          ...(assetType === "social_post" ? { platforms } : {}),
          ...(effectiveSource === "book"
            ? { bookId: selectedBook }
            : { brief: { topic: topic.trim(), keywords, brief: brief.trim() || null, audience: audience.trim() || null } }),
        });
      }
      setJobId(res.data.job_id);
      onGenerated(); // the pending card shows up right away
    } catch (err) {
      setError(getErrorMessage(err, "No se pudo iniciar la generación."));
      setIsStarting(false);
    }
  };

  const togglePlatform = (p) =>
    setPlatforms((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p]));

  return (
    <Modal open={open} onClose={onClose} title="Generar contenido con IA" maxWidth="2xl">
      <div className="space-y-5">
        {/* Type */}
        <div>
          <Label>Tipo de contenido</Label>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2" role="radiogroup" aria-label="Tipo de contenido">
            {Object.entries(ASSET_TYPES).map(([key, t]) => {
              const Icon = t.icon;
              return (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={assetType === key}
                  disabled={busy}
                  onClick={() => { setAssetType(key); setError(""); }}
                  className={clsx(
                    "flex items-center gap-2 p-3 rounded-xl border-2 text-sm font-medium text-left transition-colors",
                    assetType === key
                      ? "border-primary-500 bg-primary-50 text-primary-700"
                      : "border-gray-100 text-gray-600 hover:border-gray-200 hover:bg-gray-50",
                  )}
                >
                  <Icon size={16} className="flex-shrink-0" />
                  {t.label}
                </button>
              );
            })}
          </div>
          <p className="text-xs text-gray-400 mt-1.5">{cfg.hint}</p>
        </div>

        {/* Source */}
        <div>
          <Label>Fuente</Label>
          <div className="inline-flex rounded-lg border border-gray-200 p-0.5 bg-gray-50" role="tablist">
            {[
              { key: "brief", label: "Tema o brief", icon: Lightbulb },
              { key: "book", label: "Desde un libro", icon: BookOpen },
            ].map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={effectiveSource === key}
                disabled={busy || (key === "brief" && !cfg.brief)}
                onClick={() => { setSource(key); setError(""); }}
                className={clsx(
                  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm transition-colors disabled:opacity-40",
                  effectiveSource === key ? "bg-white shadow-sm text-primary-700 font-medium" : "text-gray-500 hover:text-gray-700",
                )}
              >
                <Icon size={14} /> {label}
              </button>
            ))}
          </div>
        </div>

        {effectiveSource === "brief" ? (
          <div className="space-y-3">
            <div>
              <Label>Tema *</Label>
              <input className={inputCls} value={topic} maxLength={200} disabled={busy}
                onChange={(e) => setTopic(e.target.value)}
                placeholder="Cómo usar IA para calificar leads B2B" />
            </div>
            <div>
              <Label hint="(Enter para agregar)">Palabras clave</Label>
              <TagInput value={keywords} onChange={setKeywords} maxTags={15} placeholder="lead scoring, CRM…" />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="sm:col-span-2">
                <Label hint="(opcional)">Brief / indicaciones</Label>
                <textarea rows={3} className={`${inputCls} resize-y`} value={brief} maxLength={3000} disabled={busy}
                  onChange={(e) => setBrief(e.target.value)}
                  placeholder="Enfocado en pymes de servicios; mencionar integración con el CRM; CTA: agendar demo." />
              </div>
              <div>
                <Label hint="(opcional)">Audiencia</Label>
                <input className={inputCls} value={audience} maxLength={200} disabled={busy}
                  onChange={(e) => setAudience(e.target.value)} placeholder="Gerentes comerciales" />
              </div>
            </div>
          </div>
        ) : (
          <div>
            <Label>Libro fuente *</Label>
            <select className={inputCls} value={selectedBook} disabled={busy}
              onChange={(e) => setSelectedBook(e.target.value)}>
              <option value="">{loadingBooks ? "Cargando libros…" : "Selecciona un libro…"}</option>
              {books.map((b) => <option key={b.id} value={b.id}>{b.title}</option>)}
            </select>
            {!loadingBooks && books.length === 0 && (
              <p className="text-xs text-gray-400 mt-1">Aún no tienes libros. Usa “Tema o brief”.</p>
            )}
            <p className="text-xs text-gray-400 mt-1">Se usa el contenido original del libro (sin traducciones ni variantes).</p>
          </div>
        )}

        {/* Options */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <Label>Idioma</Label>
            <select className={inputCls} value={language} disabled={busy} onChange={(e) => setLanguage(e.target.value)}>
              {LANGUAGES.map((l) => <option key={l} value={l}>{l}</option>)}
            </select>
          </div>
          {assetType !== "infographic" && (
            <div>
              <Label>Tono</Label>
              <select className={inputCls} value={tone} disabled={busy} onChange={(e) => setTone(e.target.value)}>
                {TONES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
            </div>
          )}
        </div>

        {assetType === "social_post" && (
          <div>
            <Label>Redes sociales</Label>
            <div className="flex flex-wrap gap-2">
              {PLATFORMS.map((p) => (
                <label key={p.value} className={clsx(
                  "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border text-sm cursor-pointer",
                  platforms.includes(p.value) ? "border-primary-400 bg-primary-50 text-primary-700" : "border-gray-200 text-gray-600",
                )}>
                  <input type="checkbox" className="sr-only" checked={platforms.includes(p.value)} disabled={busy}
                    onChange={() => togglePlatform(p.value)} />
                  {p.label}
                </label>
              ))}
            </div>
          </div>
        )}

        <p className="text-xs text-gray-400">
          Se aplican automáticamente tus lineamientos de marca (Ajustes). El resultado es un borrador: revísalo antes de publicarlo.
        </p>

        {error && (
          <p role="alert" className="flex items-start gap-1.5 rounded-lg bg-red-50 border border-red-100 px-3 py-2 text-xs text-red-700">
            <AlertCircle size={14} className="flex-shrink-0 mt-px" /> {error}
          </p>
        )}

        {jobId && (
          <div className="flex items-center gap-2 text-sm text-teal-700 bg-teal-50 rounded-lg p-3">
            <Loader2 size={14} className="animate-spin" />
            <span>El agente de “{cfg.label}” está escribiendo… puede tardar hasta un par de minutos.</span>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="sm" onClick={onClose} disabled={isStarting && !jobId}>
            {jobId ? "Cerrar (sigue en segundo plano)" : "Cancelar"}
          </Button>
          <Button variant="teal" size="sm" onClick={generate} isLoading={busy} icon={<Wand2 size={14} />}>
            Generar
          </Button>
        </div>
      </div>
    </Modal>
  );
}

// ── Preview modal ─────────────────────────────────────────────────────────────
function parseJson(text, fallback) {
  try { return JSON.parse(text || ""); } catch { return fallback; }
}

function PreviewModal({ asset, onClose, onDownload, onUpdated }) {
  const [editing, setEditing] = useState(false);
  useEffect(() => { setEditing(false); }, [asset?.id]);
  if (!asset) return null;
  const isDoc = DOCUMENT_TYPES.includes(asset.type);
  const posts = asset.type === "social_post" ? parseJson(asset.content, []) : null;
  const editable = isDoc || (Array.isArray(posts) && posts.length > 0);
  const saved = (updated) => { setEditing(false); onUpdated(updated); };

  const copy = async (text) => {
    try { await navigator.clipboard.writeText(text); toast.success("Copiado"); }
    catch { toast.error("No se pudo copiar"); }
  };

  let body;
  if (editing && isDoc) {
    body = <DocumentEditor asset={asset} onSaved={saved} onCancel={() => setEditing(false)} />;
  } else if (editing) {
    body = <PostsEditor asset={asset} posts={posts} onSaved={saved} onCancel={() => setEditing(false)} />;
  } else if (isDoc) {
    // Sandboxed iframe: the HTML comes from the model, so no scripts may run.
    const doc = `<!doctype html><html><head><meta charset="utf-8">${PREVIEW_CSP_META}<style>
      body{font-family:system-ui,sans-serif;color:#111827;line-height:1.6;padding:8px 18px;font-size:14px}
      h1{color:#312e81;font-size:22px} h2{color:#3730a3;font-size:17px} .cta{background:#eef2ff;padding:8px 12px;border-left:4px solid #4f46e5}
    </style></head><body>${asset.content || ""}</body></html>`;
    body = <iframe title="Vista previa" sandbox="" srcDoc={doc} className="w-full h-[60vh] border border-gray-100 rounded-lg bg-white" />;
  } else if (asset.type === "social_post") {
    body = (
      <div className="space-y-3 max-h-[60vh] overflow-y-auto">
        {(Array.isArray(posts) ? posts : []).map((p, i) => (
          <div key={i} className="border border-gray-100 rounded-xl p-4 bg-gray-50">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-bold uppercase tracking-wider text-gray-400">{p.platform}</span>
              <span className="flex items-center gap-2 text-xs text-gray-400">
                {p.characterCount} caracteres
                <button type="button" onClick={() => copy(p.content)} className="p-1 rounded hover:bg-gray-200" aria-label={`Copiar post de ${p.platform}`}>
                  <Copy size={12} />
                </button>
              </span>
            </div>
            <p className="text-sm text-gray-800 whitespace-pre-wrap">{p.content}</p>
          </div>
        ))}
      </div>
    );
  } else {
    const d = parseJson(asset.content, {}) || {};
    body = (
      <div className="space-y-3 max-h-[60vh] overflow-y-auto text-sm">
        <h3 className="text-lg font-semibold text-gray-900">{d.title}</h3>
        {d.subtitle && <p className="text-gray-500">{d.subtitle}</p>}
        <div className="grid sm:grid-cols-2 gap-3">
          {(d.sections || []).map((s, i) => (
            <div key={i} className="rounded-xl border border-amber-100 bg-amber-50/50 p-3">
              <p className="text-xl font-bold text-amber-600">{s.stat}</p>
              <p className="font-medium text-gray-800">{s.heading}</p>
              <p className="text-xs text-gray-500">{s.description}</p>
            </div>
          ))}
        </div>
        {d.keyPoints?.length > 0 && <ul className="list-disc pl-5 text-gray-700">{d.keyPoints.map((k, i) => <li key={i}>{k}</li>)}</ul>}
        {d.callToAction && <p className="font-medium text-primary-700">{d.callToAction}</p>}
      </div>
    );
  }

  return (
    <Modal open onClose={onClose} title={asset.title || ASSET_TYPES[asset.type]?.label} maxWidth="2xl">
      {/* RF-MKT-05: review before the asset is used in a publication */}
      <ReviewBar className="mb-3" kind="asset" id={asset.id} review={asset.review} disabled={editing}
        onChanged={(review) => onUpdated({ ...asset, review })} />
      {body}
      {/* RF-MKT-06: SEO of articles, newsletters, one-pagers and whitepapers */}
      {isDoc && asset.status === "ready" && !editing && (
        <SeoPanel className="mt-3" kind="asset" id={asset.id} version={asset.updatedAt} compact />
      )}
      {!editing && <div className="flex justify-end gap-2 pt-4">
        {editable && (
          <Button variant="secondary" size="sm" onClick={() => setEditing(true)} icon={<Pencil size={13} />}>
            Editar
          </Button>
        )}
        {isDoc && (
          <Button variant="secondary" size="sm" onClick={() => copy(asset.content || "")} icon={<Copy size={13} />}>
            Copiar HTML
          </Button>
        )}
        <Button variant="primary" size="sm" onClick={() => onDownload(asset)} icon={<Download size={13} />}>
          Descargar PDF
        </Button>
      </div>}
    </Modal>
  );
}

// ── Asset card ────────────────────────────────────────────────────────────────
function AssetCard({ asset, onDelete, onPreview, onDownload, downloading }) {
  const cfg = ASSET_TYPES[asset.type] ?? ASSET_TYPES.one_pager;
  const Icon = cfg.icon;
  const status = asset.status ?? "pending";
  const working = status === "pending" || status === "generating";

  return (
    <div className="bg-white rounded-2xl border border-gray-100 shadow-card p-5 flex flex-col gap-3">
      <div className="flex items-start gap-3">
        <div className={`w-10 h-10 rounded-xl flex items-center justify-center flex-shrink-0 ${cfg.color}`}>
          <Icon size={18} />
        </div>
        <div className="flex-1 min-w-0">
          <p className="text-sm font-semibold text-gray-900 line-clamp-2">{asset.title || cfg.label}</p>
          <p className="text-xs text-gray-400 mt-0.5">
            {cfg.label}
            {asset.language && asset.language !== "Español" ? ` · ${asset.language}` : ""}
            {asset.createdAt ? ` · ${format(new Date(asset.createdAt), "d MMM yyyy", { locale: es })}` : ""}
          </p>
        </div>
        <Badge status={STATUS_VARIANT[status] ?? "default"} label={STATUS_LABEL[status] ?? status} />
      </div>
      {status === "ready" && <ReviewBadge review={asset.review} className="self-start" />}

      {working && (
        <div className="flex items-center gap-2 text-xs text-teal-600">
          <Loader2 size={12} className="animate-spin" /> Generando…
        </div>
      )}
      {status === "error" && (
        <p className="text-xs text-red-600 line-clamp-2" title={asset.error || ""}>
          {asset.error ? `Falló: ${asset.error}` : "La generación falló. Elimínalo y vuelve a intentarlo."}
        </p>
      )}

      {!working && (
        <div className="flex gap-2 mt-auto">
          {status === "ready" && (
            <>
              <Button variant="secondary" size="sm" className="flex-1" onClick={() => onPreview(asset)} icon={<Eye size={13} />}>
                Ver
              </Button>
              <Button variant="secondary" size="sm" className="flex-1" isLoading={downloading} onClick={() => onDownload(asset)}
                icon={<Download size={13} />}>
                PDF
              </Button>
            </>
          )}
          <button
            type="button"
            onClick={() => onDelete(asset)}
            aria-label={`Eliminar ${asset.title || cfg.label}`}
            className={clsx("p-2 rounded-lg text-gray-400 hover:text-red-600 hover:bg-red-50 transition-colors", status !== "ready" && "ml-auto")}
          >
            <Trash2 size={14} />
          </button>
        </div>
      )}
    </div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────
export default function AssetList() {
  const qc = useQueryClient();
  const [typeFilter, setTypeFilter] = useState("");
  const [showGenerate, setShowGenerate] = useState(false);
  const [deleting, setDeleting] = useState(null);
  const [previewing, setPreviewing] = useState(null);

  // Deep link from a campaign: /assets?open=<assetId> opens that asset's preview.
  const [searchParams, setSearchParams] = useSearchParams();
  const openId = searchParams.get("open");
  const handledOpen = useRef(null);
  useEffect(() => {
    if (!openId || handledOpen.current === openId) return;
    handledOpen.current = openId;
    assetsApi.get(openId)
      .then((r) => {
        if (r.data?.status === "ready") setPreviewing(r.data);
        else toast(`“${r.data?.title || "Este contenido"}” todavía no está listo.`);
      })
      .catch(() => toast.error("Ese contenido ya no existe (puede que lo hayan eliminado)."))
      .finally(() => setSearchParams({}, { replace: true }));
  }, [openId, setSearchParams]);
  const [downloadingId, setDownloadingId] = useState(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["assets", typeFilter],
    queryFn: () => assetsApi.list({ asset_type: typeFilter || undefined, limit: 50 }).then((r) => r.data),
    // Poll only while something is being generated.
    refetchInterval: (q) =>
      (q.state.data?.items ?? []).some((a) => a.status === "pending" || a.status === "generating") ? 4000 : false,
  });

  const assets = data?.items ?? [];

  const deleteMut = useMutation({
    mutationFn: (id) => assetsApi.delete(id),
    onSuccess: () => { toast.success("Asset eliminado"); qc.invalidateQueries({ queryKey: ["assets"] }); setDeleting(null); },
    onError: (err) => toast.error(getErrorMessage(err, "Error al eliminar")),
  });

  const download = async (asset) => {
    setDownloadingId(asset.id);
    try {
      const res = await assetsApi.download(asset.id);
      const url = URL.createObjectURL(new Blob([res.data], { type: "application/pdf" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${fileSlug(asset.title)}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      toast.error(await getBlobErrorMessage(err, "Error al descargar"));
    } finally {
      setDownloadingId(null);
    }
  };

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <div className="flex items-center justify-between mb-6 gap-3 flex-wrap">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">Contenido con IA</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Artículos, newsletters, one-pagers, whitepapers y posts, desde un tema, palabras clave o un libro
          </p>
        </div>
        <Button variant="primary" icon={<Plus size={16} />} onClick={() => setShowGenerate(true)}>
          Generar contenido
        </Button>
      </div>

      <div className="flex gap-2 mb-5 flex-wrap">
        {[{ key: "", label: "Todos" }, ...Object.entries(ASSET_TYPES).map(([k, v]) => ({ key: k, label: v.label }))].map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTypeFilter(t.key)}
            className={clsx(
              "px-3 py-1.5 rounded-full text-sm font-medium transition-colors",
              typeFilter === t.key ? "bg-primary-600 text-white" : "bg-gray-100 text-gray-600 hover:bg-gray-200",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      {isLoading ? (
        <div className="flex justify-center py-16"><Spinner /></div>
      ) : isError ? (
        <div className="py-16 text-center text-sm text-red-500">No se pudo cargar el contenido.</div>
      ) : assets.length === 0 ? (
        <div className="flex flex-col items-center py-20 text-gray-400">
          <Wand2 size={40} className="mb-3 opacity-40" />
          <p className="text-sm">{typeFilter ? "No hay contenido de este tipo." : "Sin contenido todavía. Genera el primero con el botón de arriba."}</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {assets.map((asset) => (
            <AssetCard
              key={asset.id}
              asset={asset}
              onDelete={setDeleting}
              onPreview={setPreviewing}
              onDownload={download}
              downloading={downloadingId === asset.id}
            />
          ))}
        </div>
      )}

      {showGenerate && (
        <GenerateModal
          open={showGenerate}
          onClose={() => setShowGenerate(false)}
          onGenerated={() => qc.invalidateQueries({ queryKey: ["assets"] })}
        />
      )}

      <PreviewModal asset={previewing} onClose={() => setPreviewing(null)} onDownload={download}
        onUpdated={(updated) => { setPreviewing(updated); qc.invalidateQueries({ queryKey: ["assets"] }); }} />

      <Modal open={Boolean(deleting)} onClose={() => setDeleting(null)} title="Eliminar contenido">
        <p className="text-sm text-gray-600 mb-5">
          ¿Eliminar <strong>{deleting?.title}</strong>? Esta acción no se puede deshacer.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" onClick={() => setDeleting(null)}>Cancelar</Button>
          <Button variant="destructive" size="sm" isLoading={deleteMut.isPending}
            onClick={() => deleteMut.mutate(deleting.id)}>
            Eliminar
          </Button>
        </div>
      </Modal>
    </div>
  );
}
