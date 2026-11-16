/**
 * BookEditor — Sprint 3: WYSIWYG editor per chapter.
 *
 * Layout:
 *   Left panel (260px)  — collapsible chapter TOC
 *   Center             — TipTap rich-text editor (auto-save every 30s)
 *   Right drawer       — AI refinement toolbar (slide-in)
 *
 * Features:
 *   - Load chapter content from API
 *   - Auto-save (debounced 30 s)
 *   - Manual save button
 *   - AI refinement: rewrite, shorten, expand, fix grammar, translate
 *   - Regenerate single chapter
 *   - Before/after comparison view
 *   - SEO analysis
 */
import { useState, useEffect, useCallback, useRef, useMemo } from "react";
import { useParams, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";

// TipTap
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Placeholder from "@tiptap/extension-placeholder";
import CharacterCount from "@tiptap/extension-character-count";

import {
  Save,
  Wand2,
  ChevronLeft,
  RefreshCw,
  Check,
  AlignLeft,
  Loader2,
  Maximize2,
  Minimize2,
  FileText,
  Languages,
  Users,
  Plus,
  X,
  FileDown,
} from "lucide-react";

import { booksApi, publishingApi, personalizationApi, getErrorMessage, getBlobErrorMessage } from "@/api/axios";
import { useJobPolling } from "@/hooks/useJobPolling";
import Button from "@/components/ui/Button";
import Badge from "@/components/ui/Badge";
import Modal from "@/components/ui/Modal";
import EditorToolbar from "@/components/editor/EditorToolbar";
import ReviewBar, { ReviewDot } from "@/components/review/ReviewBar";
import SeoPanel from "@/components/seo/SeoPanel";

// ── Chapter TOC panel ─────────────────────────────────────────────────────────
// Version groups shown in the TOC: the original book, each translation (RF-MKT-09)
// and each buyer-segment variant (RF-MKT-02, optionally of a translation).
const ORIGINAL_GROUP = "__original__";
const SEGMENT_PREFIX = "seg:";
const chapterGroup = (ch) => {
  if (ch.segmentLabel) return `${SEGMENT_PREFIX}${ch.segmentLabel}${ch.language ? ` · ${ch.language}` : ""}`;
  return ch.language || ORIGINAL_GROUP;
};
const isSegmentGroup = (key) => key.startsWith(SEGMENT_PREFIX);
const groupLabel = (key) => {
  if (key === ORIGINAL_GROUP) return "Original";
  if (isSegmentGroup(key)) return `Segmento: ${key.slice(SEGMENT_PREFIX.length)}`;
  return key;
};
// Original first, then languages, then segments — each block alphabetically.
const groupRank = (key) => (key === ORIGINAL_GROUP ? 0 : isSegmentGroup(key) ? 2 : 1);
const compareGroups = (a, b) => groupRank(a) - groupRank(b) || a.localeCompare(b);

// Inside its group the "[English]" / "[Fintech · CFO]" suffix is redundant — hide it.
const displayTitle = (ch) => {
  const tag = ch.segmentLabel || ch.language;
  if (!tag) return ch.title;
  const suffix = ` [${tag}]`;
  return ch.title?.endsWith(suffix) ? ch.title.slice(0, -suffix.length) : ch.title;
};

function ChapterTOC({ chapters, activeId, onSelect, versionGroups, groupFilter, onGroupFilterChange }) {
  // Each language is its own numbered section (Original 1..n, English 1..n, …)
  // RF-MKT-05: optionally hide the chapters that are already approved.
  const [onlyUnapproved, setOnlyUnapproved] = useState(false);
  const unapproved = chapters.filter((c) => c.review?.status !== "approved").length;
  const groupKeys = groupFilter === "all" ? versionGroups : [groupFilter];
  const groups = groupKeys
    .map((key) => ({
      key,
      all: chapters.filter((c) => chapterGroup(c) === key),
    }))
    .map((g) => ({ ...g, items: g.all.filter((c) => !onlyUnapproved || c.review?.status !== "approved") }))
    .filter((g) => g.items.length > 0);
  const showGroupHeaders = groups.length > 1;

  return (
    <nav className="flex flex-col h-full">
      <div className="px-4 py-3 border-b border-gray-100 space-y-2">
        <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Capítulos</p>
        {versionGroups.length > 1 && (
          <select
            value={groupFilter}
            onChange={(e) => onGroupFilterChange(e.target.value)}
            className="w-full text-sm border border-gray-200 rounded-md px-2 py-1.5 bg-white text-gray-700 focus:outline-none focus:ring-2 focus:ring-primary-500"
            aria-label="Filtrar capítulos por versión"
          >
            <option value="all">Todas las versiones</option>
            {versionGroups.map((key) => (
              <option key={key} value={key}>{groupLabel(key)}</option>
            ))}
          </select>
        )}
        <label className="flex items-center gap-2 text-xs text-gray-500 cursor-pointer select-none">
          <input type="checkbox" checked={onlyUnapproved} onChange={(e) => setOnlyUnapproved(e.target.checked)}
            className="rounded border-gray-300 text-primary-600 focus:ring-primary-500" />
          Solo sin aprobar ({unapproved})
        </label>
      </div>
      <div className="flex-1 overflow-y-auto py-2">
        {groups.length === 0 && (
          <p className="px-4 py-6 text-xs text-gray-400 text-center">Todos los capítulos están aprobados.</p>
        )}
        {groups.map(({ key, items }) => (
          <div key={key} className="mb-2">
            {showGroupHeaders && (
              <p className="px-4 pt-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-gray-400">
                {groupLabel(key)} <span className="font-normal normal-case">· {items.length}</span>
              </p>
            )}
            <ul>
              {items.map((ch) => (
                <li key={ch.id}>
                  <button
                    onClick={() => onSelect(ch.id)}
                    className={`w-full text-left px-4 py-2.5 flex items-start gap-2.5 transition-colors group ${
                      ch.id === activeId
                        ? "bg-primary-50 text-primary-700 border-l-2 border-primary-500"
                        : "text-gray-600 hover:bg-gray-50 border-l-2 border-transparent"
                    }`}
                  >
                    <span className="flex-shrink-0 mt-0.5 text-xs font-bold text-gray-400 w-5">
                      {groups.find((g) => g.key === key).all.indexOf(ch) + 1}.
                    </span>
                    <span className="text-sm leading-snug line-clamp-2 flex-1">{displayTitle(ch)}</span>
                    <span className="mt-1.5"><ReviewDot review={ch.review} /></span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </nav>
  );
}

// ── AI Drawer ─────────────────────────────────────────────────────────────────
const REFINE_ACTIONS = [
  { id: "rewrite",  label: "Reescribir",       icon: RefreshCw,  instruction: "Rewrite this content to be clearer and more engaging while keeping the same information." },
  { id: "shorten",  label: "Acortar",           icon: Minimize2,  instruction: "Shorten this content significantly while keeping the key points." },
  { id: "expand",   label: "Expandir",          icon: Maximize2,  instruction: "Expand this content with more detail, examples, and supporting information." },
  { id: "grammar",  label: "Corregir gramática", icon: Check,      instruction: "Fix any grammar, spelling, and punctuation errors. Improve sentence structure." },
  { id: "formal",   label: "Hacer más formal",  icon: FileText,   instruction: "Make the tone more formal and professional." },
];

const countWords = (html) => (html || "").replace(/<[^>]+>/g, " ").split(/\s+/).filter(Boolean).length;

// AI proposal preview. The HTML goes through the editor schema (read-only
// TipTap) instead of dangerouslySetInnerHTML: unknown tags, attributes and
// event handlers are dropped, so model output can never run script here.
function RefinedPreview({ html }) {
  const preview = useEditor({ extensions: [StarterKit], content: html, editable: false }, [html]);
  return <EditorContent editor={preview} />;
}

function AIDrawer({ open, onClose, onApply, isRefining, refinedContent, currentWords }) {
  const [selectedAction, setSelectedAction] = useState(null);
  const [customPrompt, setCustomPrompt] = useState("");
  const proposalWords = refinedContent ? countWords(refinedContent) : 0;
  const delta = proposalWords - currentWords;
  const muchShorter = refinedContent && currentWords > 60 && proposalWords < 0.6 * currentWords;

  const handleRefine = () => {
    const instruction = selectedAction
      ? REFINE_ACTIONS.find((a) => a.id === selectedAction)?.instruction
      : customPrompt;
    if (!instruction) return;
    onApply(instruction);
  };

  return (
    <div
      className={`fixed inset-y-0 right-0 z-40 w-96 max-w-full bg-white shadow-2xl border-l border-gray-100 flex flex-col transition-transform duration-300 ${
        open ? "translate-x-0" : "translate-x-full"
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-4 border-b border-gray-100">
        <div className="flex items-center gap-2">
          <Wand2 size={18} className="text-teal-500" />
          <h3 className="text-sm font-semibold text-gray-900">Asistente IA</h3>
        </div>
        <button onClick={onClose} className="text-gray-400 hover:text-gray-600 p-1 rounded">✕</button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {/* Quick actions */}
        <div>
          <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-2">
            Acciones rápidas
          </p>
          <div className="space-y-1.5">
            {REFINE_ACTIONS.map((action) => {
              const Icon = action.icon;
              return (
                <button
                  key={action.id}
                  onClick={() => { setSelectedAction(action.id); setCustomPrompt(""); }}
                  className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm transition-colors ${
                    selectedAction === action.id
                      ? "bg-teal-50 text-teal-700 border border-teal-200"
                      : "text-gray-600 hover:bg-gray-50 border border-transparent"
                  }`}
                >
                  <Icon size={14} />
                  {action.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Custom prompt */}
        <div>
          <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-2">
            Instrucción personalizada
          </p>
          <textarea
            rows={4}
            value={customPrompt}
            onChange={(e) => { setCustomPrompt(e.target.value); setSelectedAction(null); }}
            placeholder="Ej: Añade más ejemplos prácticos de empresas reales…"
            className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm resize-none focus:outline-none focus:ring-2 focus:ring-teal-400"
          />
        </div>

        {/* Proposal preview — nothing changes in the chapter until it is accepted */}
        {isRefining && (
          <div className="flex items-center gap-2 text-xs text-teal-700 bg-teal-50 rounded-lg p-3">
            <Loader2 size={13} className="animate-spin" /> La IA está preparando una propuesta…
          </div>
        )}
        {refinedContent && !isRefining && (
          <div>
            <div className="flex items-center justify-between mb-2">
              <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Propuesta de la IA</p>
              <span className="text-xs text-gray-400" title="Palabras: actual → propuesta">
                {currentWords} → {proposalWords} palabras ({delta >= 0 ? "+" : ""}{delta})
              </span>
            </div>
            {muchShorter && (
              <p className="mb-2 rounded-lg bg-amber-50 border border-amber-100 px-2.5 py-1.5 text-xs text-amber-700">
                La propuesta es mucho más corta que el capítulo actual. Revísala antes de aceptar: reemplaza el capítulo completo.
              </p>
            )}
            <div className="tiptap-editor !min-h-0 bg-teal-50/60 rounded-lg p-3 text-sm max-h-[45vh] overflow-y-auto border border-teal-100">
              <RefinedPreview html={refinedContent} />
            </div>
          </div>
        )}
      </div>

      {/* Footer actions */}
      <div className="px-4 py-3 border-t border-gray-100 space-y-2">
        <Button
          variant="teal"
          size="md"
          className="w-full"
          onClick={handleRefine}
          isLoading={isRefining}
          disabled={!selectedAction && !customPrompt.trim()}
          icon={<Wand2 size={14} />}
        >
          {refinedContent ? "Generar otra propuesta" : "Generar propuesta"}
        </Button>
        {refinedContent && !isRefining ? (
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" className="flex-1" onClick={() => onApply("__discard__")}>
              Descartar
            </Button>
            <Button variant="primary" size="sm" className="flex-1" onClick={() => onApply("__accept__")}>
              ✓ Aceptar y aplicar
            </Button>
          </div>
        ) : (
          <p className="text-[11px] text-gray-400 text-center">
            La IA genera una propuesta del capítulo completo. Nada cambia hasta que la aceptes.
          </p>
        )}
      </div>
    </div>
  );
}

// ── Main BookEditor ────────────────────────────────────────────────────────────
// ── Translate Modal (RF-MKT-09 — Traducción y localización) ──────────────────
const COMMON_LANGUAGES = [
  "Spanish", "English", "Portuguese (Brazil)", "French", "German", "Italian",
];

function TranslateModal({ open, onClose, onSubmit }) {
  const [targetLanguage, setTargetLanguage] = useState("English");
  const [customLanguage, setCustomLanguage] = useState("");
  const [adaptCulturalNuances, setAdaptCulturalNuances] = useState(true);
  const [saveAs, setSaveAs] = useState("new_version");

  const resolvedLanguage = targetLanguage === "__custom__" ? customLanguage.trim() : targetLanguage;

  const handleSubmit = () => {
    if (!resolvedLanguage) return;
    onSubmit({ targetLanguage: resolvedLanguage, adaptCulturalNuances, saveAs });
  };

  return (
    <Modal open={open} onClose={onClose} title="Traducir libro completo">
      <div className="space-y-4">
        <p className="text-sm text-gray-500">
          Traduce todos los capítulos conservando el mensaje y adaptando referencias
          culturales para mercados internacionales.
        </p>

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Idioma destino</label>
          <select
            value={targetLanguage}
            onChange={(e) => setTargetLanguage(e.target.value)}
            className="w-full rounded-lg border border-gray-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
          >
            {COMMON_LANGUAGES.map((lang) => (
              <option key={lang} value={lang}>{lang}</option>
            ))}
            <option value="__custom__">Otro…</option>
          </select>
          {targetLanguage === "__custom__" && (
            <input
              type="text"
              value={customLanguage}
              onChange={(e) => setCustomLanguage(e.target.value)}
              placeholder="Ej: Japanese, nl, zh-CN"
              className="mt-2 w-full rounded-lg border border-gray-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500"
            />
          )}
        </div>

        <label className="flex items-start gap-2 text-sm text-gray-700">
          <input
            type="checkbox"
            checked={adaptCulturalNuances}
            onChange={(e) => setAdaptCulturalNuances(e.target.checked)}
            className="mt-0.5"
          />
          <span>
            Adaptar referencias culturales e idioms (recomendado para mercados B2B).
            Si se desactiva, la traducción es literal.
          </span>
        </label>

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Guardar como</label>
          <div className="space-y-1.5">
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input
                type="radio"
                name="saveAs"
                checked={saveAs === "new_version"}
                onChange={() => setSaveAs("new_version")}
              />
              Nuevos capítulos (conserva el original)
            </label>
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input
                type="radio"
                name="saveAs"
                checked={saveAs === "overwrite"}
                onChange={() => setSaveAs("overwrite")}
              />
              Sobrescribir el contenido actual
            </label>
          </div>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button variant="secondary" size="sm" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" size="sm" onClick={handleSubmit} disabled={!resolvedLanguage}>
            Traducir
          </Button>
        </div>
      </div>
    </Modal>
  );
}

// ── Personalize Modal (RF-MKT-02) ─────────────────────────────────────────────
const INDUSTRY_SUGGESTIONS = [
  "Retail", "Banca y servicios financieros", "Fintech", "Seguros", "Minería", "Energía",
  "Salud", "Educación", "Manufactura", "Tecnología / SaaS", "Logística y transporte",
  "Agroindustria", "Construcción e inmobiliaria", "Telecomunicaciones", "Sector público",
];
const ROLE_SUGGESTIONS = [
  "CEO / Gerente General", "CFO / Gerente de Finanzas", "CMO / Gerente de Marketing",
  "Gerente Comercial", "CTO / Gerente de TI", "Gerente de Operaciones",
  "Jefe de Compras", "Gerente de Personas / RR.HH.",
];
const COMPANY_SIZES = [
  { value: "",           label: "Cualquiera" },
  { value: "small",      label: "Pyme (1–49)" },
  { value: "medium",     label: "Mediana (50–249)" },
  { value: "enterprise", label: "Gran empresa (250+)" },
];
const MAX_SEGMENTS = 5;
const EMPTY_SEGMENT = { industry: "", companySize: "", role: "" };
const isFilledSegment = (seg) => Boolean(seg.industry.trim() || seg.companySize || seg.role.trim());

function PersonalizeModal({ open, onClose, onSubmit, activeChapter, originalsCount }) {
  const [scope, setScope] = useState("chapter");
  const [segments, setSegments] = useState([{ ...EMPTY_SEGMENT }]);

  const filled = segments.filter(isFilledSegment);
  const chapterCount = scope === "chapter" ? (activeChapter ? 1 : 0) : originalsCount;
  const variantCount = filled.length * chapterCount;
  const canSubmit = filled.length > 0 && filled.length === segments.length && chapterCount > 0;

  const updateSegment = (idx, field, value) =>
    setSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, [field]: value } : s)));
  const addSegment = () =>
    setSegments((prev) => (prev.length < MAX_SEGMENTS ? [...prev, { ...EMPTY_SEGMENT }] : prev));
  const removeSegment = (idx) => setSegments((prev) => prev.filter((_, i) => i !== idx));

  const handleSubmit = () => {
    if (!canSubmit) return;
    onSubmit({
      segments: filled.map((s) => ({
        industry: s.industry.trim() || null,
        companySize: s.companySize || null,
        role: s.role.trim() || null,
      })),
      chapterIds: scope === "chapter" ? [activeChapter.id] : undefined,
    });
  };

  const inputCls =
    "w-full rounded-lg border border-gray-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500";

  return (
    <Modal open={open} onClose={onClose} title="Personalizar por segmento" maxWidth="2xl">
      <div className="space-y-4">
        <p className="text-sm text-gray-500">
          Genera una variante del contenido para cada segmento (industria, tamaño de empresa y cargo del
          buyer persona). El texto existente se <strong>adapta</strong> —ejemplos, dolores, KPIs, tono y
          llamado a la acción— sin reescribirlo desde cero. Si ya existe una variante para un segmento, se
          reemplaza.
        </p>

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Contenido a adaptar</label>
          <div className="space-y-1.5">
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input type="radio" name="personalizeScope" checked={scope === "chapter"}
                     onChange={() => setScope("chapter")} disabled={!activeChapter} />
              Este capítulo{activeChapter ? `: ${displayTitle(activeChapter)}` : ""}
            </label>
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input type="radio" name="personalizeScope" checked={scope === "book"}
                     onChange={() => setScope("book")} />
              Todo el libro ({originalsCount} capítulo{originalsCount === 1 ? "" : "s"} original{originalsCount === 1 ? "" : "es"})
            </label>
          </div>
          {scope === "chapter" && activeChapter?.segmentLabel && (
            <p className="mt-1 text-xs text-amber-600">
              Este capítulo ya es una variante: se adaptará su capítulo de origen.
            </p>
          )}
        </div>

        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Segmentos</label>
          <div className="space-y-2">
            {segments.map((seg, idx) => (
              <div key={idx} className="grid grid-cols-1 sm:grid-cols-[1fr_auto_1fr_auto] gap-2 items-center">
                <input list="segment-industries" value={seg.industry} placeholder="Industria (ej: Fintech)"
                       onChange={(e) => updateSegment(idx, "industry", e.target.value)} className={inputCls}
                       aria-label={`Industria del segmento ${idx + 1}`} />
                <select value={seg.companySize} onChange={(e) => updateSegment(idx, "companySize", e.target.value)}
                        className={inputCls} aria-label={`Tamaño de empresa del segmento ${idx + 1}`}>
                  {COMPANY_SIZES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </select>
                <input list="segment-roles" value={seg.role} placeholder="Cargo (ej: CFO)"
                       onChange={(e) => updateSegment(idx, "role", e.target.value)} className={inputCls}
                       aria-label={`Cargo del segmento ${idx + 1}`} />
                <button type="button" onClick={() => removeSegment(idx)} disabled={segments.length === 1}
                        className="p-2 text-gray-400 hover:text-red-500 disabled:opacity-30 disabled:hover:text-gray-400"
                        aria-label={`Quitar segmento ${idx + 1}`}>
                  <X size={16} />
                </button>
              </div>
            ))}
          </div>
          <datalist id="segment-industries">
            {INDUSTRY_SUGGESTIONS.map((i) => <option key={i} value={i} />)}
          </datalist>
          <datalist id="segment-roles">
            {ROLE_SUGGESTIONS.map((r) => <option key={r} value={r} />)}
          </datalist>
          {segments.length < MAX_SEGMENTS && (
            <button type="button" onClick={addSegment}
                    className="mt-2 inline-flex items-center gap-1 text-sm text-primary-600 hover:text-primary-700">
              <Plus size={14} /> Agregar segmento
            </button>
          )}
          {segments.some((s) => !isFilledSegment(s)) && (
            <p className="mt-1 text-xs text-gray-400">
              Cada segmento necesita al menos una industria, un tamaño de empresa o un cargo.
            </p>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 pt-2">
          <span className="text-xs text-gray-500">
            {variantCount > 0 ? `Se generarán ${variantCount} variante${variantCount === 1 ? "" : "s"}` : ""}
          </span>
          <div className="flex gap-2">
            <Button variant="secondary" size="sm" onClick={onClose}>Cancelar</Button>
            <Button variant="primary" size="sm" onClick={handleSubmit} disabled={!canSubmit}>
              Personalizar
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

// "Guía B2B: Ventas" + "English" → "guia-b2b-ventas-english.pdf"
const pdfFilename = (title, groupKey) => {
  const tag = groupKey === ORIGINAL_GROUP ? "" : groupLabel(groupKey).replace(/^Segmento: /, "");
  const slug = `${title || "libro"} ${tag}`
    .normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "").toLowerCase().slice(0, 80);
  return `${slug || "libro"}.pdf`;
};

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export default function BookEditor() {
  const { id: bookId } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [activeChapterId, setActiveChapterId] = useState(null);
  const [tocOpen, setTocOpen] = useState(true);
  const [aiOpen, setAiOpen] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [refinedContent, setRefinedContent] = useState(null);
  const [isRefining, setIsRefining] = useState(false);
  const [regenJobId, setRegenJobId] = useState(null);
  const [refineJobId, setRefineJobId] = useState(null);
  const [regenProgress, setRegenProgress] = useState(0);
  const [translateOpen, setTranslateOpen] = useState(false);
  const [translateJobId, setTranslateJobId] = useState(null);
  const [translateProgress, setTranslateProgress] = useState(0);
  const [groupFilter, setGroupFilter] = useState("all");
  const [personalizeOpen, setPersonalizeOpen] = useState(false);
  const [personalizeJobId, setPersonalizeJobId] = useState(null);
  const [personalizeProgress, setPersonalizeProgress] = useState(0);
  const [isExporting, setIsExporting] = useState(false);
  const autoSaveTimerRef = useRef(null);

  // ── Fetch book + chapters ────────────────────────────────────────────────
  const { data: book } = useQuery({
    queryKey: ["book", bookId],
    queryFn: () => booksApi.getBook(bookId).then((r) => r.data),
  });

  const { data: chapters = [] } = useQuery({
    queryKey: ["chapters", bookId],
    queryFn: () => booksApi.getChapters(bookId).then((r) => r.data ?? []),
    select: (d) => d.sort((a, b) => a.orderIndex - b.orderIndex),
    onSuccess: (d) => {
      if (!activeChapterId && d.length > 0) setActiveChapterId(d[0].id);
    },
  });

  // Deep link (?chapter=<id>, e.g. from a campaign): open that chapter and its
  // version group (translation / segment). Falls back to the first chapter.
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedChapter = searchParams.get("chapter");
  useEffect(() => {
    if (!requestedChapter || chapters.length === 0) return;
    const target = chapters.find((c) => c.id === requestedChapter);
    if (target) {
      setActiveChapterId(target.id);
      setGroupFilter(chapterGroup(target));
    } else {
      toast.error("Ese capítulo ya no existe en este libro (puede que lo hayan eliminado).");
    }
    setSearchParams({}, { replace: true });
  }, [requestedChapter, chapters, setSearchParams]);

  // Auto-select first chapter
  useEffect(() => {
    if (!activeChapterId && !requestedChapter && chapters.length > 0) {
      setActiveChapterId(chapters[0].id);
    }
  }, [chapters, activeChapterId, requestedChapter]);

  const activeChapter = chapters.find((c) => c.id === activeChapterId);

  // ── Version filter: original / translations (RF-MKT-09) / segments (RF-MKT-02) ──
  const versionGroups = useMemo(() => {
    return [...new Set(chapters.map(chapterGroup))].sort(compareGroups);
  }, [chapters]);

  const visibleChapters = useMemo(
    () => (groupFilter === "all" ? chapters : chapters.filter((c) => chapterGroup(c) === groupFilter)),
    [chapters, groupFilter]
  );

  // If the selected language disappears (e.g. its chapters were deleted), reset
  useEffect(() => {
    if (groupFilter !== "all" && !versionGroups.includes(groupFilter)) setGroupFilter("all");
  }, [versionGroups, groupFilter]);

  // ── TipTap editor ─────────────────────────────────────────────────────────
  const editor = useEditor({
    extensions: [
      StarterKit,
      Placeholder.configure({ placeholder: "El contenido del capítulo aparecerá aquí…" }),
      CharacterCount,
    ],
    content: "",
    onUpdate: () => {
      setIsDirty(true);
      scheduleAutoSave();
    },
  });

  // Load chapter content into editor when chapter changes
  useEffect(() => {
    if (!editor || !activeChapter) return;
    const html = activeChapter.content ?? "<p></p>";
    if (editor.getHTML() !== html) {
      editor.commands.setContent(html, false);
      setIsDirty(false);
      setRefinedContent(null);
    }
    // Only when another chapter is opened: re-running on every save of the same
    // chapter would overwrite what the user is typing.
  }, [activeChapter?.id, editor]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Auto-save ─────────────────────────────────────────────────────────────
  const saveCurrentChapter = useCallback(async (silent = false) => {
    if (!editor || !activeChapterId) return;
    const content = editor.getHTML();
    try {
      setIsSaving(true);
      await booksApi.saveContent(bookId, activeChapterId, { content });
      queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
      setIsDirty(false);
      if (!silent) toast.success("Guardado");
    } catch (err) {
      console.error("[Guardar] falló:", err?.response?.status, err?.response?.data);
      // Even an auto-save failure must be visible: otherwise edits are lost on reload.
      toast.error(`Error al guardar: ${getErrorMessage(err, "error desconocido")}`, { id: "save-error", duration: 8000 });
    } finally {
      setIsSaving(false);
    }
  }, [editor, bookId, activeChapterId, queryClient]);

  const scheduleAutoSave = useCallback(() => {
    clearTimeout(autoSaveTimerRef.current);
    autoSaveTimerRef.current = setTimeout(() => saveCurrentChapter(true), 30_000);
  }, [saveCurrentChapter]);

  // Keyboard shortcut Ctrl/Cmd+S
  useEffect(() => {
    const handler = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "s") {
        e.preventDefault();
        saveCurrentChapter();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [saveCurrentChapter]);

  // ── AI Refine ────────────────────────────────────────────────────────────
  const handleRefine = useCallback(async (instruction) => {
    if (instruction === "__discard__") {
      setRefinedContent(null);
      return;
    }
    if (instruction === "__accept__") {
      if (!refinedContent || !activeChapterId) return;
      // Persist the proposal itself (not whatever the editor serialises), then
      // show it. If the save fails the proposal stays in the panel and the
      // real server error is shown — nothing is silently lost.
      clearTimeout(autoSaveTimerRef.current);
      setIsSaving(true);
      try {
        await booksApi.saveContent(bookId, activeChapterId, { content: refinedContent });
        editor.commands.setContent(refinedContent, false);
        setIsDirty(false);
        setRefinedContent(null);
        queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
        toast.success("Cambios de la IA aplicados y guardados");
      } catch (err) {
        console.error("[IA] no se pudo guardar la propuesta:", err?.response?.status, err?.response?.data);
        toast.error(`No se pudo guardar: ${getErrorMessage(err, "error desconocido")}`, { duration: 8000 });
      } finally {
        setIsSaving(false);
      }
      return;
    }
    if (!activeChapterId || refineJobId) return;
    try {
      setIsRefining(true);
      setRefinedContent(null);
      // Enqueues a background job; the result arrives via useJobPolling below.
      const res = await booksApi.refineContent(bookId, activeChapterId, {
        instruction,
        current_content: editor.getHTML(),   // includes unsaved edits
      });
      setRefineJobId(res.data.job_id);
    } catch (err) {
      toast.error(getErrorMessage(err, "Error al refinar contenido"));
      setIsRefining(false);
    }
  }, [editor, bookId, activeChapterId, refinedContent, refineJobId, queryClient]);

  useJobPolling(refineJobId, {
    onComplete: (job) => {
      setRefineJobId(null);
      setIsRefining(false);
      const html = job.result?.refinedContent ?? "";
      if (!html) {
        toast.error("La IA no devolvió contenido. Intenta de nuevo.");
        return;
      }
      setRefinedContent(html);
      toast.success("Propuesta lista: revísala en el panel y acéptala para aplicarla", { duration: 5000 });
    },
    onError: (err) => {
      setRefineJobId(null);
      setIsRefining(false);
      toast.error(`Error al refinar contenido: ${err ?? "desconocido"}`);
    },
  });

  // ── Regenerate single chapter ─────────────────────────────────────────────
  const regenerateChapter = useCallback(async () => {
    if (!activeChapterId) return;
    try {
      const res = await booksApi.generateChapterContent(bookId, activeChapterId, {
        style: book?.writingStyle || "professional",
      });
      setRegenJobId(res.data.job_id);
    } catch (err) {
      toast.error(getErrorMessage(err, "Error al regenerar capítulo"));
    }
  }, [bookId, activeChapterId, book]);

  useJobPolling(regenJobId, {
    onProgress: setRegenProgress,
    onComplete: (job) => {
      setRegenJobId(null);
      // The load-content effect only runs when the chapter *id* changes, so a
      // regenerated chapter kept showing the old text (and a later save would
      // overwrite the new content with it). Push the new HTML in directly.
      const html = job.result?.chapter?.content;
      if (editor && html) {
        editor.commands.setContent(html, false);
        setIsDirty(false);
        setRefinedContent(null);
      }
      queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
      toast.success("Capítulo regenerado");
    },
    onError: (err) => {
      toast.error(`Error: ${err}`);
      setRegenJobId(null);
    },
  });

  // ── Translate book (RF-MKT-09) ────────────────────────────────────────────
  const handleTranslate = useCallback(async ({ targetLanguage, adaptCulturalNuances, saveAs }) => {
    if (!bookId || translateJobId) return;
    try {
      const res = await publishingApi.translate(bookId, {
        targetLanguage,
        adaptCulturalNuances,
        saveAs,
      });
      setTranslateJobId(res.data.job_id);
      setTranslateProgress(0);
      setTranslateOpen(false);
    } catch (err) {
      toast.error(getErrorMessage(err, "Error al traducir el libro"));
    }
  }, [bookId, translateJobId]);

  useJobPolling(translateJobId, {
    onProgress: setTranslateProgress,
    onComplete: (job) => {
      console.log("[Traducir] job completado:", job);
      setTranslateJobId(null);
      queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
      try {
        const { chaptersOk = 0, chaptersError = 0 } = job?.result ?? {};
        if (chaptersError > 0) {
          toast.error(`Traducción terminada con errores: ${chaptersOk} ok, ${chaptersError} fallidos`, { duration: 6000 });
        } else {
          toast.success(`Traducción completada: ${chaptersOk} capítulo(s) traducido(s)`, { duration: 6000 });
        }
      } catch (e) {
        console.error("[Traducir] error mostrando el toast de finalización:", e);
        toast.success("Traducción completada", { duration: 6000 });
      }
    },
    onError: (err) => {
      console.error("[Traducir] job falló:", err);
      setTranslateJobId(null);
      toast.error(`Error al traducir: ${err ?? "desconocido"}`, { duration: 6000 });
    },
  });

  // ── Personalize by segment (RF-MKT-02) ────────────────────────────────────
  const originalsCount = useMemo(
    () => chapters.filter((c) => !c.sourceChapterId && (c.contentAvailable || c.content)).length,
    [chapters]
  );

  const handlePersonalize = useCallback(async (payload) => {
    if (!bookId || personalizeJobId) return;
    try {
      if (isDirty) await saveCurrentChapter(true); // adapt what the user sees, not a stale version
      const res = await personalizationApi.personalize(bookId, payload);
      setPersonalizeJobId(res.data.job_id);
      setPersonalizeProgress(0);
      setPersonalizeOpen(false);
    } catch (err) {
      toast.error(getErrorMessage(err, "Error al personalizar el contenido"));
    }
  }, [bookId, personalizeJobId, isDirty, saveCurrentChapter]);

  useJobPolling(personalizeJobId, {
    onProgress: setPersonalizeProgress,
    onComplete: (job) => {
      setPersonalizeJobId(null);
      queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
      const { variantsOk = 0, variantsError = 0, segments = [], errors = [] } = job?.result ?? {};
      if (variantsError > 0) {
        const reason = errors[0]?.error ? ` Motivo: ${String(errors[0].error).slice(0, 140)}` : "";
        toast.error(`Personalización con errores: ${variantsOk} ok, ${variantsError} fallidas.${reason}`, { duration: 8000 });
      } else {
        toast.success(
          `Personalización lista: ${variantsOk} variante(s)${segments.length ? ` — ${segments.join(", ")}` : ""}`,
          { duration: 6000 }
        );
      }
    },
    onError: (err) => {
      setPersonalizeJobId(null);
      toast.error(`Error al personalizar: ${err ?? "desconocido"}`, { duration: 6000 });
    },
  });

  // ── Chapter switch (save first if dirty) ──────────────────────────────────
  const switchChapter = async (newId) => {
    if (isDirty) await saveCurrentChapter(true);
    setActiveChapterId(newId);
    setRefinedContent(null);
    setRefineJobId(null);   // drop an in-flight refine — its result is for the old chapter
    setIsRefining(false);
  };

  // Changing the filter jumps to the first chapter of that language if the
  // current one is hidden by it (goes through switchChapter → saves if dirty).
  const handleGroupFilterChange = async (value) => {
    setGroupFilter(value);
    if (value === "all") return;
    const inFilter = chapters.filter((c) => chapterGroup(c) === value);
    if (inFilter.length > 0 && !inFilter.some((c) => c.id === activeChapterId)) {
      await switchChapter(inFilter[0].id);
    }
  };

  // ── PDF export: the version being looked at (filter, else the active chapter's) ──
  const exportGroup =
    groupFilter !== "all" ? groupFilter : activeChapter ? chapterGroup(activeChapter) : ORIGINAL_GROUP;
  const exportLabel = groupLabel(exportGroup);

  const handleExportPdf = async () => {
    const ids = chapters.filter((c) => chapterGroup(c) === exportGroup).map((c) => c.id);
    if (ids.length === 0) return;
    setIsExporting(true);
    try {
      if (isDirty) await saveCurrentChapter(true); // export what is on screen
      const res = await booksApi.exportPdf(bookId, { chapterIds: ids });
      downloadBlob(res.data, pdfFilename(book?.title, exportGroup));
      toast.success(`PDF descargado (${exportLabel})`);
      // Exporting a translation can fix chapter titles still in the source language.
      if (exportGroup !== ORIGINAL_GROUP) queryClient.invalidateQueries({ queryKey: ["chapters", bookId] });
    } catch (err) {
      toast.error(await getBlobErrorMessage(err, "No se pudo generar el PDF"), { duration: 6000 });
    } finally {
      setIsExporting(false);
    }
  };

  const wordCount = editor?.storage.characterCount?.words() ?? 0;
  const charCount = editor?.storage.characterCount?.characters() ?? 0;

  // ── Render ────────────────────────────────────────────────────────────────
  return (
    <div className="flex h-[calc(100vh-64px)] overflow-hidden bg-gray-50">
      {/* TOC Panel */}
      <div
        className={`flex-shrink-0 bg-white border-r border-gray-100 transition-all duration-300 ${
          tocOpen ? "w-64" : "w-0 overflow-hidden"
        }`}
      >
        {chapters.length > 0 && (
          <ChapterTOC
            chapters={visibleChapters}
            activeId={activeChapterId}
            onSelect={switchChapter}
            versionGroups={versionGroups}
            groupFilter={groupFilter}
            onGroupFilterChange={handleGroupFilterChange}
          />
        )}
      </div>

      {/* Main Editor Area */}
      <div className="flex-1 flex flex-col overflow-hidden">
        {/* Top bar */}
        <div className="flex items-center justify-between px-4 py-3 bg-white border-b border-gray-100 shadow-sm">
          <div className="flex items-center gap-2">
            <button
              onClick={() => setTocOpen((v) => !v)}
              className="p-1.5 rounded-lg text-gray-400 hover:text-gray-600 hover:bg-gray-100 transition-colors"
              title="Toggle TOC"
            >
              <AlignLeft size={18} />
            </button>
            <button
              onClick={() => navigate(`/books`)}
              className="flex items-center gap-1 text-sm text-gray-500 hover:text-gray-700 transition-colors"
            >
              <ChevronLeft size={16} />
              {book?.title ?? "Libros"}
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            {isDirty && (
              <span className="text-xs text-amber-500 font-medium">Sin guardar</span>
            )}
            {isSaving && <Loader2 size={14} className="animate-spin text-gray-400" />}

            <button
              onClick={regenerateChapter}
              disabled={Boolean(regenJobId)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium text-gray-600 border border-gray-200 hover:bg-gray-50 disabled:opacity-50 transition-colors"
              title="Regenerar este capítulo con IA"
            >
              {regenJobId
                ? <><Loader2 size={12} className="animate-spin" /> {regenProgress}%</>
                : <><RefreshCw size={12} /> Regenerar</>}
            </button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setAiOpen((v) => !v)}
              icon={<Wand2 size={14} />}
            >
              IA
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setTranslateOpen(true)}
              disabled={Boolean(translateJobId)}
              icon={translateJobId ? <Loader2 size={14} className="animate-spin" /> : <Languages size={14} />}
            >
              {translateJobId ? `Traduciendo ${translateProgress}%` : "Traducir"}
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setPersonalizeOpen(true)}
              disabled={Boolean(personalizeJobId)}
              icon={personalizeJobId ? <Loader2 size={14} className="animate-spin" /> : <Users size={14} />}
            >
              {personalizeJobId ? `Personalizando ${personalizeProgress}%` : "Personalizar"}
            </Button>

            <Button
              variant="secondary"
              size="sm"
              onClick={handleExportPdf}
              isLoading={isExporting}
              disabled={isExporting || chapters.length === 0}
              icon={<FileDown size={14} />}
              title={`Descargar PDF — versión: ${exportLabel}`}
            >
              PDF
            </Button>

            <Button
              variant="primary"
              size="sm"
              onClick={() => saveCurrentChapter()}
              isLoading={isSaving}
              icon={<Save size={14} />}
            >
              Guardar
            </Button>
          </div>
        </div>

        {/* Chapter title */}
        {activeChapter && (
          <div className="px-8 pt-6 pb-2 bg-white border-b border-gray-50">
            <div className="flex items-center gap-2 max-w-3xl mx-auto">
              <span className="text-sm font-medium text-gray-400">
                Capítulo {chapters.filter((c) => chapterGroup(c) === chapterGroup(activeChapter)).findIndex((c) => c.id === activeChapterId) + 1}
                {chapterGroup(activeChapter) !== ORIGINAL_GROUP && ` · ${groupLabel(chapterGroup(activeChapter))}`}
              </span>
              <Badge status={activeChapter.status ?? "draft"} />
            </div>
            <h2 className="text-2xl font-bold text-gray-900 mt-1 max-w-3xl mx-auto">
              {displayTitle(activeChapter)}
            </h2>
            {/* RF-MKT-05: approve / reject this chapter before it is published */}
            <ReviewBar
              className="max-w-3xl mx-auto mt-3"
              kind="chapter"
              id={activeChapterId}
              bookId={bookId}
              review={activeChapter.review}
              disabled={!activeChapter.content && !isDirty}
              beforeDecide={isDirty ? () => saveCurrentChapter(true) : undefined}
              onChanged={() => queryClient.invalidateQueries({ queryKey: ["chapters", bookId] })}
            />
            {/* RF-MKT-06: SEO evaluation of the saved chapter */}
            {activeChapter.content && (
              <SeoPanel className="max-w-3xl mx-auto mt-2" kind="chapter" id={activeChapterId} bookId={bookId}
                version={activeChapter.updatedAt ?? activeChapter.content.length} unsaved={isDirty} />
            )}
          </div>
        )}

        {/* Editor */}
        <div className="flex-1 overflow-y-auto">
          <div className="max-w-3xl mx-auto px-8 py-6">
            <div className="bg-white rounded-xl border border-gray-100 shadow-card overflow-hidden">
              <EditorToolbar editor={editor} />
              <EditorContent
                editor={editor}
                className="tiptap-editor max-w-none min-h-[60vh] p-6 focus:outline-none text-gray-800"
              />
            </div>

            {/* Word count */}
            <div className="flex justify-end gap-4 mt-2 text-xs text-gray-400">
              <span>{wordCount.toLocaleString()} palabras</span>
              <span>{charCount.toLocaleString()} caracteres</span>
            </div>
          </div>
        </div>
      </div>

      {/* AI Drawer */}
      <AIDrawer
        open={aiOpen}
        onClose={() => setAiOpen(false)}
        onApply={handleRefine}
        isRefining={isRefining}
        refinedContent={refinedContent}
        currentWords={wordCount}
      />

      {/* Backdrop for AI drawer on mobile */}
      {aiOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/20 lg:hidden"
          onClick={() => setAiOpen(false)}
        />
      )}

      {/* Translate Modal (RF-MKT-09) */}
      <TranslateModal
        open={translateOpen}
        onClose={() => setTranslateOpen(false)}
        onSubmit={handleTranslate}
      />

      {/* Personalize Modal (RF-MKT-02) */}
      <PersonalizeModal
        open={personalizeOpen}
        onClose={() => setPersonalizeOpen(false)}
        onSubmit={handlePersonalize}
        activeChapter={activeChapter}
        originalsCount={originalsCount}
      />
    </div>
  );
}
