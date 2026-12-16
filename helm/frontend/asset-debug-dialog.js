function connectAssetDebugDialog(dialog, opener, editor, sample, prepare) {
  let lastField;
  editor.addEventListener("focusin", event => {
    if (event.target.matches("input, textarea, select")) lastField = event.target;
  });
  opener.addEventListener("click", () => {
    prepare();
    dialog.showModal();
    sample.focus({preventScroll:true});
  });
  dialog.querySelector("[data-return-editor]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    const target = lastField?.isConnected && !lastField.matches(":disabled") ? lastField : opener;
    target.focus({preventScroll:true});
    const bounds = target.getBoundingClientRect();
    if (bounds.top < 0 || bounds.bottom > innerHeight) target.scrollIntoView({block:"center"});
  });
  return {resetFocus() { lastField = null; }};
}
