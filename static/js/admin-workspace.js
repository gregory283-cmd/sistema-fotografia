(() => {
  const input = document.getElementById("admin-albums-images");
  const preview = document.getElementById("workspace-album-preview");
  const message = document.getElementById("workspace-album-files");
  let imageUrls = [];
  function updateFiles() {
    imageUrls.forEach(url => URL.revokeObjectURL(url));
    imageUrls = [];
    preview.replaceChildren();
    const files = [...input.files];
    message.textContent = files.length ? `${files.length} fotografías · ${(files.reduce((sum, file) => sum + file.size, 0) / 1024 / 1024).toLocaleString("es-VE", {maximumFractionDigits: 1})} MB` : "";
    for (const file of files.slice(0, 4)) {
      const image = document.createElement("img");
      const url = URL.createObjectURL(file);
      imageUrls.push(url);
      image.src = url;
      image.alt = file.name;
      image.addEventListener("error", () => image.remove(), {once: true});
      preview.append(image);
    }
  }
  if (input && preview && message) {
    input.addEventListener("change", updateFiles);
    input.form.addEventListener("reset", () => requestAnimationFrame(updateFiles));
    const zone = input.closest(".workspace-dropzone");
    zone?.addEventListener("dragover", event => {event.preventDefault(); zone.classList.add("is-dragging");});
    zone?.addEventListener("dragleave", () => zone.classList.remove("is-dragging"));
    zone?.addEventListener("drop", event => {
      event.preventDefault();
      zone.classList.remove("is-dragging");
      if (event.dataTransfer?.files.length) {input.files = event.dataTransfer.files; input.dispatchEvent(new Event("change", {bubbles: true}));}
    });
    window.addEventListener("pagehide", () => imageUrls.forEach(url => URL.revokeObjectURL(url)));
  }
})();