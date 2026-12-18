document.querySelectorAll("label").forEach(label => {
  if (label.classList.contains("sr-only")) return;

  const control = label.control || label.querySelector("input, select, textarea");
  if (!control || ["button", "checkbox", "hidden", "radio", "reset", "submit"].includes(control.type)) return;

  const marker = document.createElement("span");
  marker.className = `field-requirement-marker ${control.required ? "is-required" : "is-optional"}`;
  marker.setAttribute("aria-hidden", "true");
  marker.textContent = control.required ? "*" : "(opcional)";

  if (label.contains(control)) {
    const controlWrapper = [...label.children].find(child => child === control || child.contains(control)) || control;
    const titleText = [...label.childNodes].find(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
    if (titleText) {
      const title = document.createElement("span");
      title.className = "field-label-copy";
      label.insertBefore(title, titleText);
      title.append(titleText, marker);
    } else {
      const titleElement = [...label.children].filter(child => child !== controlWrapper && !child.contains(control)).at(-1);
      if (titleElement) titleElement.append(" ", marker);
      else label.insertBefore(marker, controlWrapper);
    }
  } else {
    label.append(" ", marker);
  }
});
