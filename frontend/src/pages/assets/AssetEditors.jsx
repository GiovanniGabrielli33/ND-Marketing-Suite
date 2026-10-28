/**
 * Editors for AI-generated assets (RF-MKT-05): documents (article, newsletter,
 * one-pager, whitepaper) are edited with TipTap; social posts one per platform.
 * Saving goes through PUT /assets/{id}/content, which sends an approved asset
 * back to "por revisar".
 */
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { useEditor, EditorContent } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Save } from "lucide-react";

import { assetsApi, getErrorMessage } from "@/api/axios";
import Button from "@/components/ui/Button";
import EditorToolbar from "@/components/editor/EditorToolbar";

// Same per-platform limits used by the publications module (RF-MKT-08).
const POST_LIMITS = { twitter: 280, x: 280, instagram: 2200, linkedin: 3000 };

function useSave(asset, onSaved) {
  return useMutation({
    mutationFn: (data) => assetsApi.updateContent(asset.id, data).then((r) => r.data),
    onSuccess: (data) => {
      toast.success(asset.review?.status === "approved"
        ? "Guardado. Como cambió, vuelve a quedar por revisar."
        : "Cambios guardados.");
      onSaved(data);
    },
    onError: (err) => toast.error(getErrorMessage(err, "No se pudo guardar.")),
  });
}

export function DocumentEditor({ asset, onSaved, onCancel }) {
  const [title, setTitle] = useState(asset.title || "");
  const editor = useEditor({ extensions: [StarterKit], content: asset.content || "<p></p>" });
  const save = useSave(asset, onSaved);

  return (
    <div className="space-y-3">
      <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} aria-label="Título"
        className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-primary-500" />
      <div className="border border-gray-100 rounded-xl overflow-hidden">
        <EditorToolbar editor={editor} />
        <EditorContent editor={editor}
          className="tiptap-editor max-w-none h-[50vh] overflow-y-auto p-4 focus:outline-none text-sm text-gray-800" />
      </div>
      <div className="flex justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={onCancel}>Cancelar</Button>
        <Button size="sm" icon={<Save size={13} />} loading={save.isPending} disabled={!title.trim() || editor?.isEmpty}
          onClick={() => save.mutate({ title: title.trim(), content: editor.getHTML() })}>
          Guardar
        </Button>
      </div>
    </div>
  );
}

export function PostsEditor({ asset, posts, onSaved, onCancel }) {
  const [texts, setTexts] = useState(() => posts.map((p) => p.content || ""));
  const save = useSave(asset, onSaved);
  const over = posts.some((p, i) => POST_LIMITS[p.platform] && texts[i].length > POST_LIMITS[p.platform]);
  const empty = texts.some((t) => !t.trim());

  return (
    <div className="space-y-3 max-h-[60vh] overflow-y-auto">
      {posts.map((p, i) => {
        const limit = POST_LIMITS[p.platform];
        const len = texts[i].length;
        return (
          <div key={p.platform} className="border border-gray-100 rounded-xl p-3 bg-gray-50">
            <div className="flex items-center justify-between mb-1.5">
              <label htmlFor={`post-${p.platform}`} className="text-xs font-bold uppercase tracking-wider text-gray-400">
                {p.platform}
              </label>
              <span className={`text-xs ${limit && len > limit ? "text-red-600 font-medium" : "text-gray-400"}`}>
                {len}{limit ? ` / ${limit}` : ""} caracteres
              </span>
            </div>
            <textarea id={`post-${p.platform}`} rows={5} value={texts[i]}
              onChange={(e) => setTexts((cur) => cur.map((t, j) => (j === i ? e.target.value : t)))}
              className="w-full border border-gray-200 rounded-lg px-3 py-2 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-primary-500" />
          </div>
        );
      })}
      <div className="flex justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={onCancel}>Cancelar</Button>
        <Button size="sm" icon={<Save size={13} />} loading={save.isPending} disabled={over || empty}
          onClick={() => save.mutate({ posts: posts.map((p, i) => ({ platform: p.platform, content: texts[i] })) })}>
          Guardar
        </Button>
      </div>
    </div>
  );
}
