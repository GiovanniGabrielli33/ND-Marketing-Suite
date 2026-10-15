/**
 * BookWorkflow — multi-step wizard for creating or editing a book concept.
 *
 * Routes handled:
 *   /books/new          → create flow (step 1 fresh)
 *   /books/:id/edit     → edit flow (prefill from API)
 *
 * Steps:
 *   1. BookForm     — title, description, keywords, style, type, chapter count
 *   2. BookChapters — review/edit AI-generated structure, then trigger full generation
 *
 * Flow:
 *   Step 1 submit  → POST /books (or PUT when the book exists)
 *                 → no written chapters yet: POST /books/:id/chapters/generate (job)
 *                   → poll job → on complete, load chapters → Step 2
 *                 → book already has written chapters (edit): load them → Step 2
 *                   in "edit" mode (structure changes keep the content; regenerating
 *                   the outline REPLACES the chapters and is confirmed first)
 *   Step 2 confirm → POST /books/:id/content/generate (job; onlyMissing in edit mode)
 *                 → poll job → on complete, navigate to editor /books/:id/editor
 */
import { useState, useCallback, useMemo } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { BookOpen, List, CheckCircle2 } from "lucide-react";

import { booksApi, getErrorMessage } from "@/api/axios";
import { useJobPolling } from "@/hooks/useJobPolling";
import { Spinner, FullPageSpinner } from "@/components/ui/Spinner";
import BookForm from "./BookForm";
import BookChapters, { chapterHasContent } from "./BookChapters";

// ── Step indicator ────────────────────────────────────────────────────────────
const STEPS = [
  { id: 1, label: "Concepto", icon: BookOpen },
  { id: 2, label: "Capítulos", icon: List },
  { id: 3, label: "Generando", icon: CheckCircle2 },
];

function StepBar({ current }) {
  return (
    <ol className="flex items-center gap-0 mb-8">
      {STEPS.map((step, idx) => {
        const Icon = step.icon;
        const isActive = step.id === current;
        const isDone = step.id < current;
        return (
          <li key={step.id} className="flex items-center flex-1">
            <div className="flex flex-col items-center w-full">
              <div
                className={`flex items-center justify-center w-9 h-9 rounded-full border-2 transition-colors ${
                  isActive
                    ? "border-primary-600 bg-primary-600 text-white"
                    : isDone
                    ? "border-primary-400 bg-primary-50 text-primary-500"
                    : "border-gray-200 bg-white text-gray-400"
                }`}
              >
                <Icon size={16} />
              </div>
              <span
                className={`mt-1 text-xs font-medium ${
                  isActive ? "text-primary-600" : isDone ? "text-primary-400" : "text-gray-400"
                }`}
              >
                {step.label}
              </span>
            </div>
            {idx < STEPS.length - 1 && (
              <div
                className={`flex-1 h-0.5 mx-2 rounded ${
                  isDone ? "bg-primary-300" : "bg-gray-200"
                }`}
              />
            )}
          </li>
        );
      })}
    </ol>
  );
}

// ── Step 2 → server sync ──────────────────────────────────────────────────────
// Step 2 edits are local (new chapters carry a temporary uuid). Diff them against
// the original chapters stored in Firestore: delete removed ones, create new ones,
// update edited titles/descriptions, then save the order. Translations / segment
// variants (sourceChapterId) are left untouched and kept after the originals.
// Real ids are written back to local state as they are created, so a retry after
// a partial failure doesn't create duplicates.
async function syncChapters(bookId, local, setLocal) {
  const server = (await booksApi.getChapters(bookId)).data ?? [];
  const originals = server.filter((c) => !c.sourceChapterId);
  const derived = server
    .filter((c) => c.sourceChapterId)
    .sort((a, b) => (a.orderIndex ?? 0) - (b.orderIndex ?? 0));
  const byId = new Map(originals.map((c) => [c.id, c]));
  const keep = new Set(local.map((c) => c.id));
  const realId = new Map(); // temp uuid → Firestore id

  try {
    for (const c of originals) {
      if (!keep.has(c.id)) await booksApi.deleteChapter(bookId, c.id);
    }
    for (const c of local) {
      const stored = byId.get(c.id);
      const fields = { title: c.title.trim(), description: c.description ?? "" };
      if (!stored) {
        const res = await booksApi.addChapter(bookId, fields);
        realId.set(c.id, res.data.id);
      } else if (stored.title !== fields.title || (stored.description ?? "") !== fields.description) {
        await booksApi.updateChapter(bookId, c.id, fields);
      }
    }
  } finally {
    if (realId.size) {
      setLocal((prev) => prev.map((c) => (realId.has(c.id) ? { ...c, id: realId.get(c.id) } : c)));
    }
  }

  const ids = local.map((c) => realId.get(c.id) ?? c.id);
  await booksApi.reorderChapters(bookId, { chapter_ids: [...ids, ...derived.map((c) => c.id)] });
}

// ── Main component ────────────────────────────────────────────────────────────
export default function BookWorkflow() {
  const { id: bookId } = useParams(); // undefined for /books/new
  const isEditing = Boolean(bookId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [step, setStep] = useState(1);
  const [currentBook, setCurrentBook] = useState(null); // populated after step 1
  const [chapters, setChapters] = useState([]);          // populated after chapter gen
  const [chapterJobId, setChapterJobId] = useState(null);
  const [contentJobId, setContentJobId] = useState(null);
  const [chapterProgress, setChapterProgress] = useState(0);
  const [contentProgress, setContentProgress] = useState(0);
  const [outlineCount, setOutlineCount] = useState(null);

  // ── Fetch existing book for editing ────────────────────────────────────────
  const { data: existingBook, isLoading: loadingBook } = useQuery({
    queryKey: ["book", bookId],
    queryFn: () => booksApi.getBook(bookId),
    enabled: isEditing,
    select: (d) => d.data,
  });

  // ── Chapter outline (AI) ───────────────────────────────────────────────────
  // `replace` is required by the API when the book already has chapters: the
  // new outline replaces them (it used to append a second set on edit).
  const startOutline = useCallback(async (id, count, replace) => {
    try {
      const genRes = await booksApi.generateChapters(id, { chapter_count: count, replace });
      setChapterProgress(0);
      setChapterJobId(genRes.data.job_id);
    } catch (err) {
      toast.error(getErrorMessage(err, "No se pudo iniciar la generación de capítulos"));
    }
  }, []);

  // ── Step 1: save book concept ──────────────────────────────────────────────
  // Once the book exists (edit, or "Volver" from step 2 in the create flow) the
  // form UPDATES it — re-submitting used to create a duplicate book.
  const targetId = bookId ?? currentBook?.id;
  const saveMutation = useMutation({
    mutationFn: (data) =>
      targetId ? booksApi.updateBook(targetId, data) : booksApi.createBook(data),
    onSuccess: async (res, formData) => {
      const book = res.data;
      setCurrentBook(book);
      // The API response may not echo the count back (older books).
      const count = formData.chapterCount ?? book.chapterCount ?? 5;
      setOutlineCount(count);

      let server = [];
      if (targetId) {
        try {
          server = (await booksApi.getChapters(book.id)).data ?? [];
        } catch (err) {
          toast.error(getErrorMessage(err, "No se pudieron cargar los capítulos"));
          return;
        }
      }
      const originals = server
        .filter((c) => !c.sourceChapterId)
        .sort((a, b) => (a.orderIndex ?? 0) - (b.orderIndex ?? 0));

      if (originals.some(chapterHasContent)) {
        // Written book: keep its chapters, go straight to the structure editor.
        setChapters(originals);
        setStep(2);
        if (count !== originals.length) {
          toast(`El libro mantiene sus ${originals.length} capítulos. Usa "Regenerar índice con IA" para crear ${count} nuevos.`, { icon: "ℹ️", duration: 6000 });
        }
        return;
      }
      // Nothing written yet → (re)build the outline; an empty outline left by a
      // previous attempt is replaced.
      await startOutline(book.id, count, server.length > 0);
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, "Error al guardar el libro"));
    },
  });

  // ── Poll chapter generation job ───────────────────────────────────────────
  useJobPolling(chapterJobId, {
    onProgress: setChapterProgress,
    onComplete: async () => {
      setChapterJobId(null);
      // Fetch fresh chapters from the API (originals only)
      const res = await booksApi.getChapters(currentBook.id);
      const rawChapters = (res.data ?? []).filter((c) => !c.sourceChapterId);
      setChapters(rawChapters.sort((a, b) => a.orderIndex - b.orderIndex));
      queryClient.invalidateQueries({ queryKey: ["books"] });
      queryClient.invalidateQueries({ queryKey: ["book", currentBook.id] });
      setStep(2);
    },
    onError: (err) => {
      toast.error(`Generación de capítulos fallida: ${err}`);
      setChapterJobId(null);
    },
  });

  // ── Step 2: trigger content generation ────────────────────────────────────
  // onlyMissing → write just the chapters without content (edit mode).
  const startContent = useCallback(async ({ onlyMissing = false } = {}) => {
    if (!currentBook) return;
    try {
      // Persist what the user did in step 2 (add / delete / edit / reorder)
      // before the AI writes the content.
      await syncChapters(currentBook.id, chapters, setChapters);

      if (onlyMissing && !chapters.some((c) => !chapterHasContent(c))) {
        queryClient.invalidateQueries({ queryKey: ["books"] });
        queryClient.invalidateQueries({ queryKey: ["book", currentBook.id] });
        toast.success("Cambios guardados");
        navigate(`/books/${currentBook.id}/editor`);
        return;
      }

      const res = await booksApi.generateAllContent(currentBook.id, {
        style: currentBook.writingStyle || "professional",
        onlyMissing,
      });
      setContentProgress(0);
      setContentJobId(res.data.job_id);
      setStep(3);
    } catch (err) {
      toast.error(getErrorMessage(err, "Error al iniciar la generación"));
    }
  }, [currentBook, chapters, navigate, queryClient]);

  const generateContent = useCallback(() => startContent(), [startContent]);
  const saveEdits = useCallback(() => startContent({ onlyMissing: true }), [startContent]);
  const regenerateOutline = useCallback(() => {
    if (currentBook) startOutline(currentBook.id, outlineCount ?? 5, true);
  }, [currentBook, outlineCount, startOutline]);

  // Edit mode = the chapters on screen already carry written content.
  const stepMode = useMemo(
    () => (chapters.some(chapterHasContent) ? "edit" : "create"),
    [chapters]
  );

  // ── Poll content generation job ───────────────────────────────────────────
  useJobPolling(contentJobId, {
    onProgress: setContentProgress,
    onComplete: () => {
      setContentJobId(null);
      queryClient.invalidateQueries({ queryKey: ["books"] });
      toast.success("¡Contenido generado! Abriendo editor…");
      navigate(`/books/${currentBook.id}/editor`);
    },
    onError: (err) => {
      toast.error(`Generación de contenido fallida: ${err}`);
      setContentJobId(null);
      setStep(2);
    },
  });

  // Prefill from the saved book: on edit, and also after "Volver" from step 2
  // (the form remounts and used to come back empty).
  const sourceBook = currentBook ?? (isEditing ? existingBook : null);
  // Memoized: BookForm resets itself whenever this object changes identity.
  const formInitialData = useMemo(() => (sourceBook
    ? {
        title: sourceBook.title,
        description: sourceBook.description,
        targetAudience: sourceBook.targetAudience,
        keywords: sourceBook.keywords ?? [],
        writingStyle: sourceBook.writingStyle ?? "professional",
        contentType: sourceBook.contentType ?? "ebook",
        chapterCount: outlineCount ?? sourceBook.chapterCount ?? 5,
      }
    : null), [sourceBook, outlineCount]);

  // ── Render ────────────────────────────────────────────────────────────────
  if (isEditing && loadingBook) return <FullPageSpinner />;


  return (
    <div className="max-w-2xl mx-auto px-4 py-8">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-gray-900">
          {isEditing ? "Editar libro" : "Nuevo libro"}
        </h1>
        <p className="text-gray-500 text-sm mt-1">
          {isEditing
            ? "Modifica el concepto y la estructura. El contenido ya escrito se conserva."
            : "Define el concepto y deja que la IA construya la estructura por ti."}
        </p>
      </div>

      <div className="bg-white rounded-2xl shadow-card border border-gray-100 p-6">
        <StepBar current={step} />

        {/* Step 1: concept form */}
        {step === 1 && (
          <BookForm
            initialData={formInitialData}
            onSubmit={(data) => saveMutation.mutate(data)}
            isLoading={saveMutation.isPending || Boolean(chapterJobId)}
          />
        )}

        {/* Chapter generation in-progress indicator */}
        {step <= 2 && chapterJobId && (
          <div className="mt-6 space-y-2">
            <div className="flex justify-between text-xs text-gray-500">
              <span className="flex items-center gap-1.5">
                <Spinner size="sm" />
                {step === 2 ? "Reemplazando capítulos con un índice nuevo…" : "Generando estructura de capítulos…"}
              </span>
              <span>{chapterProgress}%</span>
            </div>
            <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
              <div
                className="h-full bg-primary-500 rounded-full transition-all duration-500"
                style={{ width: `${chapterProgress}%` }}
              />
            </div>
          </div>
        )}

        {/* Step 2: chapter list */}
        {step === 2 && (
          <BookChapters
            chapters={chapters}
            onChaptersChange={setChapters}
            onGenerate={generateContent}
            onBack={() => setStep(1)}
            isGenerating={Boolean(contentJobId || chapterJobId)}
            progress={contentProgress}
            mode={stepMode}
            onSave={saveEdits}
            onRegenerateContent={generateContent}
            onRegenerateOutline={regenerateOutline}
            outlineCount={outlineCount}
          />
        )}

        {/* Step 3: full content generation in-progress */}
        {step === 3 && (
          <div className="flex flex-col items-center py-16 space-y-6">
            <div className="w-16 h-16 rounded-full bg-teal-50 flex items-center justify-center">
              <Spinner size="lg" className="text-teal-500" />
            </div>
            <div className="text-center">
              <h3 className="text-lg font-semibold text-gray-900">
                Generando contenido completo
              </h3>
              <p className="text-sm text-gray-500 mt-1">
                La IA está escribiendo cada capítulo. Esto puede tardar unos minutos.
              </p>
            </div>
            <div className="w-full max-w-xs space-y-1.5">
              <div className="flex justify-between text-xs text-gray-400">
                <span>Progreso</span>
                <span>{contentProgress}%</span>
              </div>
              <div className="h-3 bg-gray-100 rounded-full overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-teal-400 to-primary-500 rounded-full transition-all duration-700"
                  style={{ width: `${contentProgress}%` }}
                />
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
