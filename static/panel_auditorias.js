// Panel de auditorías: tooltip compartido para los gráficos (puntos, barras y segmentos con data-tip).
(function () {
  const tooltip = document.querySelector(".pa-tooltip");
  if (!tooltip) return;

  function mostrar(elemento, x, y) {
    tooltip.textContent = elemento.dataset.tip;
    tooltip.hidden = false;
    const ancho = tooltip.offsetWidth;
    const izquierda = Math.min(Math.max(8, x - ancho / 2), window.innerWidth - ancho - 8);
    tooltip.style.left = izquierda + "px";
    tooltip.style.top = Math.max(8, y - tooltip.offsetHeight - 12) + "px";
  }

  function ocultar() {
    tooltip.hidden = true;
  }

  document.addEventListener("pointermove", (evento) => {
    const elemento = evento.target.closest("[data-tip]");
    if (elemento) mostrar(elemento, evento.clientX, evento.clientY);
    else ocultar();
  });

  document.addEventListener("focusin", (evento) => {
    const elemento = evento.target.closest("[data-tip]");
    if (!elemento) return;
    const caja = elemento.getBoundingClientRect();
    mostrar(elemento, caja.left + caja.width / 2, caja.top);
  });

  document.addEventListener("focusout", ocultar);
  document.addEventListener("keydown", (evento) => {
    if (evento.key === "Escape") ocultar();
  });
  window.addEventListener("scroll", ocultar, { passive: true });
})();
