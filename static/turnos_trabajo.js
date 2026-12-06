// Turnos de trabajo: búsqueda, filtros y contador de cambios sin guardar.
document.addEventListener("DOMContentLoaded", function () {
  const form = document.querySelector("[data-ws-form]");
  if (!form) return;

  const filas = Array.from(form.querySelectorAll("[data-ws-fila]"));
  const buscar = document.querySelector("[data-ws-buscar]");
  const vacio = document.querySelector("[data-ws-vacio]");
  const contador = document.querySelector("[data-ws-contador]");
  const guardar = document.querySelector("[data-ws-guardar]");
  const botonesFiltro = Array.from(document.querySelectorAll("[data-filtro]"));
  const botonesTurno = Array.from(document.querySelectorAll("[data-filtro-turno]"));
  let filtro = "todos";
  let turno = "";
  let enviando = false;

  function valorActual(control) {
    return control.type === "checkbox" ? (control.checked ? "1" : "0") : control.value;
  }

  function filaCambiada(fila) {
    return Array.from(fila.querySelectorAll("[data-ws-cambio]")).some(function (control) {
      return valorActual(control) !== control.dataset.original;
    });
  }

  function actualizarCambios() {
    let total = 0;
    filas.forEach(function (fila) {
      const cambiada = filaCambiada(fila);
      fila.classList.toggle("is-changed", cambiada);
      if (cambiada) total += 1;
    });
    contador.textContent = total === 0 ? "Sin cambios pendientes" : total === 1 ? "1 cambio sin guardar" : total + " cambios sin guardar";
    guardar.disabled = total === 0;
    form.classList.toggle("has-changes", total > 0);
    return total;
  }

  function aplicarFiltros() {
    const texto = (buscar && buscar.value || "").trim().toLowerCase();
    let visibles = 0;
    filas.forEach(function (fila) {
      let ok = !texto || (fila.dataset.buscar || "").includes(texto);
      if (filtro === "sin-turno") ok = ok && fila.dataset.turno === "sin-turno";
      if (filtro === "nuevos") ok = ok && fila.dataset.nuevo === "1";
      if (filtro === "fuera") ok = ok && fila.dataset.fuera === "1";
      if (turno) ok = ok && fila.dataset.turno === turno;
      fila.hidden = !ok;
      if (ok) visibles += 1;
    });
    if (vacio) vacio.hidden = visibles > 0 || filas.length === 0;
  }

  function marcar(botones, activo) {
    botones.forEach(function (boton) {
      const on = boton === activo;
      boton.classList.toggle("is-active", on);
      boton.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  botonesFiltro.forEach(function (boton) {
    boton.addEventListener("click", function () {
      filtro = boton.dataset.filtro;
      marcar(botonesFiltro, boton);
      aplicarFiltros();
    });
  });

  botonesTurno.forEach(function (boton) {
    boton.addEventListener("click", function () {
      turno = turno === boton.dataset.filtroTurno ? "" : boton.dataset.filtroTurno;
      marcar(botonesTurno, turno ? boton : null);
      aplicarFiltros();
    });
  });

  if (buscar) buscar.addEventListener("input", aplicarFiltros);
  form.addEventListener("change", actualizarCambios);
  form.addEventListener("submit", function () { enviando = true; });
  window.addEventListener("beforeunload", function (evento) {
    if (!enviando && actualizarCambios() > 0) {
      evento.preventDefault();
      evento.returnValue = "";
    }
  });

  actualizarCambios();
});
