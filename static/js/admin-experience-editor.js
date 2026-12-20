(() => {
  document.querySelectorAll("[data-experience-image-preview]").forEach(preview => {
    const form = preview.closest(".experience-editor-fields");
    const input = form?.querySelector('input[type="file"]');
    input?.addEventListener("change", () => {
      const file = input.files?.[0];
      if (!file) return;
      const image = document.createElement("img");
      image.alt = `Vista previa: ${file.name}`;
      image.src = URL.createObjectURL(file);
      image.addEventListener("load", () => URL.revokeObjectURL(image.src), { once: true });
      preview.replaceChildren(image);
    });
  });
})();