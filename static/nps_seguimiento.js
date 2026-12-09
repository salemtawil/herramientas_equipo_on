// Seguimiento de detractores de NPS: guarda cada fila sin recargar, así la lista no vuelve al inicio.
// En escritorio arma una vista dividida: la lista a la izquierda y, a la derecha, el detalle del caso
// elegido con su formulario. Sin JavaScript el formulario se envía normal y el servidor vuelve a la misma fila.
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
    var fila = form.closest("tr") || document.getElementById(form.elements.ancla.value);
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

  function texto(raiz, selector) {
    var el = raiz && raiz.querySelector(selector);
    return el ? el.textContent.trim() : "";
  }

  function crear(etiqueta, clase, contenido) {
    var el = document.createElement(etiqueta);
    if (clase) el.className = clase;
    if (contenido) el.textContent = contenido;
    return el;
  }

  function armarVistaDividida() {
    var tabla = document.querySelector(".nps-det-tabla");
    if (!tabla || !window.matchMedia("(min-width: 901px)").matches) return;
    var filas = Array.prototype.slice.call(tabla.querySelectorAll("tbody tr"));
    if (!filas.length) return;

    var envoltura = tabla.closest(".table-wrap");
    var vista = crear("div", "nps-vd top-space");
    envoltura.classList.remove("top-space");
    envoltura.parentNode.insertBefore(vista, envoltura);
    vista.appendChild(envoltura);
    var detalle = crear("aside", "nps-vd-detalle");
    detalle.setAttribute("aria-label", "Detalle del detractor");
    detalle.id = "nps-vd-detalle";
    vista.appendChild(detalle);

    var actual = null;
    function abrir(fila, enfocar) {
      if (actual === fila) return;
      if (actual) actual.celdaForm.appendChild(actual.form);
      filas.forEach(function (f) {
        f.classList.toggle("nps-vd-activa", f === fila);
        if (f === fila) f.setAttribute("aria-current", "true"); else f.removeAttribute("aria-current");
      });
      var u = fila.querySelector(".nps-usuario");
      var c = fila.querySelector(".nps-comentario");
      detalle.textContent = "";

      var cabecera = crear("div", "nps-vd-detalle__cabecera");
      var quien = crear("div");
      quien.appendChild(crear("strong", "", texto(u, "strong")));
      quien.appendChild(crear("div", "small", texto(u, ".nps-sistema") + " · " + texto(u, ".small")));
      cabecera.appendChild(quien);
      cabecera.appendChild(crear("span", "hero-badge", texto(c, ".nps-puntaje")));
      detalle.appendChild(cabecera);

      var datos = crear("dl");
      datos.appendChild(crear("dt", "", "Respondió"));
      datos.appendChild(crear("dd", "", texto(c, ".small").replace(/^·\s*/, "")));
      datos.appendChild(crear("dt", "", "Plazo"));
      datos.appendChild(crear("dd", "", texto(c, ".nps-plazo") || "—"));
      detalle.appendChild(datos);
      detalle.appendChild(crear("p", "nps-vd-detalle__comentario", texto(c, ".nps-comentario__texto")));

      var form = fila.querySelector("form[data-nps-seguimiento]") || fila.formSeguimiento;
      fila.formSeguimiento = form;
      actual = { fila: fila, form: form, celdaForm: fila.celdaSeguimiento };
      detalle.appendChild(form);
      if (enfocar) form.querySelector("select").focus();
    }

    filas.forEach(function (fila) {
      fila.celdaSeguimiento = fila.querySelector("form[data-nps-seguimiento]").parentNode;
      fila.tabIndex = 0;
      fila.setAttribute("aria-controls", "nps-vd-detalle");
      fila.addEventListener("click", function (evento) {
        if (!evento.target.closest(".nps-sel")) abrir(fila, false);
      });
      fila.addEventListener("keydown", function (evento) {
        if (evento.target !== fila) return;
        if (evento.key === "Enter" || evento.key === " ") {
          evento.preventDefault();
          abrir(fila, true);
        } else if (evento.key === "ArrowDown" || evento.key === "ArrowUp") {
          evento.preventDefault();
          var otra = filas[filas.indexOf(fila) + (evento.key === "ArrowDown" ? 1 : -1)];
          if (otra) { otra.focus(); abrir(otra, false); }
        }
      });
    });

    var ancla = window.location.hash ? document.getElementById(window.location.hash.slice(1)) : null;
    abrir(filas.indexOf(ancla) >= 0 ? ancla : filas[0], false);
  }

  // Selección múltiple: marcar varios casos (o todos) y aplicarles el mismo estado de una vez.
  function armarSeleccion() {
    var form = document.querySelector("[data-nps-masivo]");
    if (!form) return;
    var casillas = Array.prototype.slice.call(document.querySelectorAll('input[name="seleccion"][form="nps-masivo"]'));
    var todos = document.querySelector("[data-nps-todos]");
    var conteo = form.querySelector("[data-nps-conteo-seleccion]");
    var aplicar = form.querySelector("[data-nps-aplicar]");
    var quitar = form.querySelector("[data-nps-quitar]");
    var ultima = null;

    function marcadas() {
      return casillas.filter(function (c) { return c.checked; });
    }

    function actualizar() {
      var n = marcadas().length;
      casillas.forEach(function (c) { c.closest("tr").classList.toggle("nps-fila--marcada", c.checked); });
      todos.checked = n > 0 && n === casillas.length;
      todos.indeterminate = n > 0 && n < casillas.length;
      conteo.textContent = n ? n + (n === 1 ? " seleccionado" : " seleccionados") + " de " + casillas.length
        : "Marca los casos en la lista para cambiarlos juntos";
      form.classList.toggle("nps-masivo--activa", n > 0);
      aplicar.disabled = n === 0;
      quitar.hidden = n === 0;
    }

    todos.hidden = false;
    todos.addEventListener("change", function () {
      casillas.forEach(function (c) { c.checked = todos.checked; });
      ultima = null;
      actualizar();
    });
    casillas.forEach(function (casilla) {
      casilla.addEventListener("click", function (evento) {
        // Shift + clic marca (o desmarca) todo el tramo desde la última casilla tocada.
        if (evento.shiftKey && ultima && ultima !== casilla) {
          var a = casillas.indexOf(ultima), b = casillas.indexOf(casilla);
          casillas.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(function (c) { c.checked = casilla.checked; });
        }
        ultima = casilla;
        actualizar();
      });
    });
    quitar.addEventListener("click", function () {
      casillas.forEach(function (c) { c.checked = false; });
      ultima = null;
      actualizar();
    });
    form.addEventListener("submit", function (evento) {
      var n = marcadas().length;
      var opcion = form.elements.estado.selectedOptions[0];
      if (!n || !window.confirm("¿Pasar " + n + (n === 1 ? " caso" : " casos") + " a «" + opcion.textContent + "»?")) {
        evento.preventDefault();
        return;
      }
      aplicar.disabled = true;
      aplicar.textContent = "Guardando…";
    });
    actualizar();
  }

  function iniciar() {
    armarVistaDividida();
    armarSeleccion();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();

  document.addEventListener("submit", guardar);
  document.addEventListener("input", marcarCambio);
  document.addEventListener("change", marcarCambio);
})();
