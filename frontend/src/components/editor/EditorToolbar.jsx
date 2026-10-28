/**
 * EditorToolbar — formatting buttons for a TipTap editor (book chapters, AI assets).
 */
export default function EditorToolbar({ editor }) {
  if (!editor) return null;
  const btn = (active, onClick, children, title) => (
    <button
      type="button"
      title={title}
      onClick={onClick}
      className={`p-1.5 rounded text-sm transition-colors ${
        active ? "bg-primary-100 text-primary-700" : "text-gray-500 hover:bg-gray-100"
      }`}
    >
      {children}
    </button>
  );

  return (
    <div className="flex flex-wrap items-center gap-0.5 px-3 py-2 border-b border-gray-100 bg-gray-50 rounded-t-xl">
      {btn(editor.isActive("bold"), () => editor.chain().focus().toggleBold().run(), <b>B</b>, "Bold")}
      {btn(editor.isActive("italic"), () => editor.chain().focus().toggleItalic().run(), <i>I</i>, "Italic")}
      {btn(editor.isActive("heading", { level: 1 }), () => editor.chain().focus().toggleHeading({ level: 1 }).run(), "H1", "Heading 1")}
      {btn(editor.isActive("heading", { level: 2 }), () => editor.chain().focus().toggleHeading({ level: 2 }).run(), "H2", "Heading 2")}
      {btn(editor.isActive("heading", { level: 3 }), () => editor.chain().focus().toggleHeading({ level: 3 }).run(), "H3", "Heading 3")}
      <div className="w-px h-5 bg-gray-200 mx-1" />
      {btn(editor.isActive("bulletList"), () => editor.chain().focus().toggleBulletList().run(), "• List", "Bullet list")}
      {btn(editor.isActive("orderedList"), () => editor.chain().focus().toggleOrderedList().run(), "1. List", "Numbered list")}
      {btn(editor.isActive("blockquote"), () => editor.chain().focus().toggleBlockquote().run(), '" "', "Blockquote")}
      <div className="w-px h-5 bg-gray-200 mx-1" />
      {btn(false, () => editor.chain().focus().undo().run(), "↩", "Undo")}
      {btn(false, () => editor.chain().focus().redo().run(), "↪", "Redo")}
    </div>
  );
}
