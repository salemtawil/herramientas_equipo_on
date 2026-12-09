// Seguimiento de detractores de NPS: guarda cada fila sin recargar, así la lista no vuelve al inicio.
// Sin JavaScript el formulario se envía normal y el servidor vuelve a la misma fila.
(function () {
  "use strict";

  function ajustarConteo(clave, delta) {
    var valor = document.querySelector('[data-conteo="' + clave + '"]');
    if (valor) valor.textContent = Math.max(0, (parseInt(valor.textContent, 10) || 0) + delta);
  }

  function guardar(evento) {
    var form = evento.target;
    if (!form.matches("[data-nps-seguimiento]")) return;
    evento.preventDefault();
    var fila = form.closest("tr");
    var aviso = form.querySelector(".nps-seguimiento__estado");
    var boton = form.querySelector('button[type="submit"]');
    boton.disabled = true;
    aviso.textContent = "Guardando…";
    aviso.classList.remove("nps-seguimiento__estado--error");

    fetch(form.action, { method: "POST", body: new FormData(form), headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        return r.json().catch(function () {
          return { ok: false, mensaje: "No se pudo guardar (respuesta inesperada del servidor)." };
        });
      })
      .then(function (datos) {
        if (!datos.ok) throw new Error(datos.mensaje || "No se pudo guardar.");
        var anterior = fila.dataset.estado;
        if (anterior !== datos.estado) {
          ajustarConteo(anterior, -1);
          ajustarConteo(datos.estado, 1);
          if (fila.dataset.vencido && anterior === "pendiente") ajustarConteo("fuera_plazo", -1);
          if (fila.dataset.vencido && datos.estado === "pendiente") ajustarConteo("fuera_plazo", 1);
          fila.classList.remove("nps-fila--" + anterior);
          fila.classList.add("nps-fila--" + datos.estado);
          fila.dataset.estado = datos.estado;
        }
        fila.classList.toggle("nps-fila--fuera", !datos.sigue_en_lista);
        form.classList.remove("nps-seguimiento--sin-guardar");
        aviso.textContent = "Guardado: " + datos.estado_texto + " · " + datos.actualizado +
          (datos.sigue_en_lista ? "" : " · sale de esta lista al recargar");
      })
      .catch(function (error) {
        aviso.textContent = error.message || "No se pudo guardar.";
        aviso.classList.add("nps-seguimiento__estado--error");
      })
      .then(function () {
        boton.disabled = false;
      });
  }

  function marcarCambio(evento) {
    var form = evento.target.closest("[data-nps-seguimiento]");
    if (!form || form.classList.contains("nps-seguimiento--sin-guardar")) return;
    form.classList.add("nps-seguimiento--sin-guardar");
    form.querySelector(".nps-seguimiento__estado").textContent = "Cambios sin guardar";
  }

  document.addEventListener("submit", guardar);
  document.addEventListener("input", marcarCambio);
  document.addEventListener("change", marcarCambio);
})();
