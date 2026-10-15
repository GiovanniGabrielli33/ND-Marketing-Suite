/**
 * BookForm — Step 1 of the book creation / editing wizard.
 * Captures: title, description, target audience, keywords, writing style, content type.
 * On submit, calls onSubmit(data) so the parent (BookWorkflow) can proceed to Step 2.
 */
import { useEffect } from "react";
import { useForm, Controller } from "react-hook-form";
import { BookOpen, Info, Minus, Plus } from "lucide-react";

import { Input } from "@/components/ui/Input";
import Button from "@/components/ui/Button";
import TagInput from "@/components/ui/TagInput";

const WRITING_STYLES = [
  { value: "professional", label: "Profesional" },
  { value: "conversational", label: "Conversacional" },
  { value: "academic",      label: "Académico" },
  { value: "creative",      label: "Creativo" },
  { value: "technical",     label: "Técnico" },
];

const CONTENT_TYPES = [
  { value: "whitepaper",   label: "White Paper" },
  { value: "ebook",        label: "eBook" },
  { value: "guide",        label: "Guía Práctica" },
  { value: "case_study",   label: "Caso de Estudio" },
  { value: "report",       label: "Informe" },
];

const CHAPTER_PRESETS = [3, 5, 7, 10, 12, 15];
const MIN_CHAPTERS = 1;
const MAX_CHAPTERS = 15; // keep in sync with backend app/schemas/book.py
const clampChapters = (n) =>
  Math.min(MAX_CHAPTERS, Math.max(MIN_CHAPTERS, Math.round(Number(n)) || MIN_CHAPTERS));

// Click a preset or fine-tune with − / + (1–15). Replaces the old radio group,
// whose sr-only inputs had no `peer` class, so the choice was never shown.
function ChapterCountPicker({ value, onChange }) {
  const n = clampChapters(value ?? 5);
  const stepBtn =
    "w-9 h-9 flex items-center justify-center rounded-lg border border-gray-200 text-gray-600 hover:bg-gray-50 disabled:opacity-40 disabled:hover:bg-transparent";
  return (
    <div className="flex flex-wrap items-center gap-3">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Cantidades sugeridas">
        {CHAPTER_PRESETS.map((p) => (
          <button
            key={p}
            type="button"
            aria-pressed={p === n}
            onClick={() => onChange(p)}
            className={`w-10 h-10 rounded-lg border-2 text-sm font-semibold transition-colors ${
              p === n
                ? "border-primary-600 bg-primary-50 text-primary-700"
                : "border-gray-200 text-gray-600 hover:border-primary-300"
            }`}
          >
            {p}
          </button>
        ))}
      </div>
      <div className="flex items-center gap-1.5 pl-3 border-l border-gray-100">
        <button type="button" className={stepBtn} aria-label="Un capítulo menos"
          disabled={n <= MIN_CHAPTERS} onClick={() => onChange(n - 1)}>
          <Minus size={14} />
        </button>
        <input
          type="number"
          min={MIN_CHAPTERS}
          max={MAX_CHAPTERS}
          value={n}
          aria-label="Número de capítulos"
          onChange={(e) => e.target.value !== "" && onChange(clampChapters(e.target.value))}
          className="w-14 h-9 text-center border border-gray-200 rounded-lg text-sm font-semibold focus:outline-none focus:ring-2 focus:ring-primary-500"
        />
        <button type="button" className={stepBtn} aria-label="Un capítulo más"
          disabled={n >= MAX_CHAPTERS} onClick={() => onChange(n + 1)}>
          <Plus size={14} />
        </button>
      </div>
    </div>
  );
}

export default function BookForm({ initialData = null, onSubmit, isLoading = false }) {
  const {
    register,
    handleSubmit,
    control,
    reset,
    formState: { errors },
  } = useForm({
    defaultValues: {
      title: "",
      description: "",
      targetAudience: "",
      keywords: [],
      writingStyle: "professional",
      contentType: "ebook",
      chapterCount: 5,
      ...initialData,
    },
  });

  // Populate form when editing an existing book
  useEffect(() => {
    if (initialData) reset(initialData);
  }, [initialData, reset]);

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="space-y-6">
      {/* Title */}
      <div>
        <Input
          label="Título del libro *"
          placeholder="e.g. Guía Definitiva de Marketing Digital para PYMEs"
          error={errors.title?.message}
          {...register("title", {
            required: "El título es obligatorio",
            minLength: { value: 5, message: "Mínimo 5 caracteres" },
            maxLength: { value: 150, message: "Máximo 150 caracteres" },
          })}
        />
      </div>

      {/* Description */}
      <div>
        <label className="block text-sm font-medium text-gray-700 mb-1">
          Descripción / Propósito *
        </label>
        <textarea
          rows={4}
          placeholder="Describe el objetivo del libro, qué problema resuelve, y qué aprenderá el lector…"
          className={`block w-full rounded-lg border px-3 py-2 text-sm text-gray-900 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500 resize-none ${
            errors.description ? "border-red-500" : "border-gray-300"
          }`}
          {...register("description", {
            required: "La descripción es obligatoria",
            minLength: { value: 20, message: "Mínimo 20 caracteres" },
            maxLength: { value: 1500, message: "Máximo 1500 caracteres" },
          })}
        />
        {errors.description && (
          <p className="mt-1 text-xs text-red-600">{errors.description.message}</p>
        )}
      </div>

      {/* Two-column row: style + type */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        {/* Writing Style */}
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">
            Estilo de escritura
          </label>
          <select
            className="block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm text-gray-900 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500"
            {...register("writingStyle")}
          >
            {WRITING_STYLES.map((s) => (
              <option key={s.value} value={s.value}>{s.label}</option>
            ))}
          </select>
        </div>

        {/* Content Type */}
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">
            Tipo de contenido
          </label>
          <select
            className="block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm text-gray-900 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500"
            {...register("contentType")}
          >
            {CONTENT_TYPES.map((c) => (
              <option key={c.value} value={c.value}>{c.label}</option>
            ))}
          </select>
        </div>
      </div>

      {/* Target Audience */}
      <div>
        <Input
          label="Audiencia objetivo"
          placeholder="e.g. Directores de marketing de empresas B2B con 50–500 empleados"
          {...register("targetAudience")}
        />
      </div>

      {/* Keywords */}
      <div>
        <label className="block text-sm font-medium text-gray-700 mb-1">
          Palabras clave / Temas principales
          <span className="ml-1 text-gray-400 font-normal">(Enter o coma para añadir)</span>
        </label>
        <Controller
          name="keywords"
          control={control}
          render={({ field }) => (
            <TagInput
              value={field.value}
              onChange={field.onChange}
              placeholder="marketing, SEO, contenido…"
              maxTags={20}
            />
          )}
        />
      </div>

      {/* Chapter count */}
      <div>
        <label className="block text-sm font-medium text-gray-700 mb-2">
          Número de capítulos
        </label>
        <Controller
          name="chapterCount"
          control={control}
          render={({ field }) => (
            <ChapterCountPicker value={field.value} onChange={(v) => field.onChange(clampChapters(v))} />
          )}
        />
        <p className="mt-1.5 flex items-center gap-1 text-xs text-gray-400">
          <Info size={12} />
          Entre 1 y 15. La IA generará este número de capítulos; en el paso siguiente puedes añadir, quitar o reordenar.
        </p>
      </div>

      {/* Actions */}
      <div className="flex justify-end pt-2">
        <Button
          type="submit"
          variant="primary"
          size="lg"
          isLoading={isLoading}
          icon={<BookOpen size={18} />}
        >
          Continuar → Definir capítulos
        </Button>
      </div>
    </form>
  );
}
