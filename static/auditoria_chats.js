// Auditoría de chats: alcance del formulario y procesamiento del lote paso a paso.
(function () {
  "use strict";

  function normalizar(texto) {
    return String(texto || "")
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .trim();
  }

  // «muestra», «fija» o «todos»: la opción elegida en «¿Cuántos chats auditar?».
  function modoCantidad() {
    const elegido = document.querySelector('input[name="modo_cantidad"]:checked');
    return elegido ? elegido.value : "fija";
  }

  function iniciarSelector() {
    const selector = document.querySelector("[data-ac-selector]");
    if (!selector) return;
    const buscador = selector.querySelector("[data-ac-buscar]");
    const resumen = selector.querySelector("[data-ac-resumen]");
    const campoChats = document.querySelector("[data-ac-chats]");
    const cantidad = document.querySelector("[data-ac-cantidad]");
    const dato = (nombre) => parseInt(cantidad && cantidad.getAttribute(nombre), 10) || 0;
    const cupo = parseInt(selector.getAttribute("data-ac-cupo"), 10) || 0;
    const llamadasPorChat = parseFloat(selector.getAttribute("data-ac-llamadas")) || 2;
    const grupos = Array.from(selector.querySelectorAll("[data-ac-grupo]"));
    const casillas = () => Array.from(selector.querySelectorAll('input[name="agentes"]'));

    function actualizarGrupos() {
      grupos.forEach((grupo) => {
        const todos = grupo.querySelector("[data-ac-grupo-todos]");
        const agentes = Array.from(grupo.querySelectorAll('input[name="agentes"]'));
        if (!todos || !agentes.length) return;
        const marcados = agentes.filter((c) => c.checked).length;
        todos.checked = marcados === agentes.length;
        todos.indeterminate = marcados > 0 && marcados < agentes.length;
      });
    }

    function actualizarResumen() {
      const marcados = casillas().filter((c) => c.checked).length;
      const modo = modoCantidad();
      const maxAgentes = dato("data-ac-max-agentes");
      if (modo === "todos") {
        resumen.textContent = marcados
          ? marcados + (marcados === 1 ? " agente" : " agentes") + " · todos sus chats auditables del período." +
            (maxAgentes && marcados > maxAgentes ? " ⚠ Marca hasta " + maxAgentes + " agentes." : "")
          : "Marca los agentes que quieres auditar.";
        resumen.classList.toggle("is-warning", Boolean(maxAgentes && marcados > maxAgentes));
        return;
      }
      // Con la muestra recomendada la cantidad se calcula en el lote: aquí se cuenta su máximo.
      const muestra = modo === "muestra";
      const porAgente = muestra ? dato("data-ac-muestra-base") : Math.max(1, parseInt(campoChats && campoChats.value, 10) || 1);
      // Cantidades propias elegidas con los botones del conteo; el resto de agentes usa la cantidad general.
      const propias = {};
      document.querySelectorAll("[data-ac-chats-agente]").forEach((campo) => {
        propias[campo.getAttribute("data-ac-chats-agente")] = parseInt(campo.value, 10) || 0;
      });
      const elegidos = casillas().filter((c) => c.checked);
      const cantidades = elegidos.map((c) => propias[c.value] || porAgente);
      const total = cantidades.reduce((suma, n) => suma + n, 0);
      const detalle = elegidos
        .filter((c) => propias[c.value])
        .map((c) => c.closest("[data-ac-agente]").textContent.trim() + ": " + propias[c.value]);
      let texto;
      if (!marcados) {
        texto = "Marca los agentes o turnos completos que quieres auditar.";
      } else {
        texto = marcados + (marcados === 1 ? " agente" : " agentes") + (muestra ? " · muestra recomendada: como máximo " : " · ") + total + " chats a auditar (~" + Math.ceil(total * llamadasPorChat) + " llamadas a la IA)";
        if (detalle.length) texto += " · " + detalle.join(", ");
        const rapida = dato("data-ac-rapida");
        if (maxAgentes && marcados > maxAgentes && (muestra || (rapida && Math.max(...cantidades) > rapida))) {
          texto += " · ⚠ " + (muestra ? "con la muestra recomendada" : "con más de " + rapida + " chats por agente") + " marca hasta " + maxAgentes + " agentes";
        }
        if (cupo > 0 && total > cupo) {
          const dias = Math.ceil(total / cupo);
          texto += " · ⚠ supera el cupo diario de la IA (~" + cupo + "/día): el lote tardará " + (muestra ? "hasta " : "") + "unos " + dias + " días";
        } else if (cupo > 0) {
          texto += " · cabe en el cupo diario de la IA (~" + cupo + "/día)";
        }
      }
      resumen.textContent = texto;
      resumen.classList.toggle("is-warning", cupo > 0 && total > cupo || texto.includes("marca hasta"));
    }

    function refrescar() {
      actualizarGrupos();
      actualizarResumen();
    }

    selector.addEventListener("change", (evento) => {
      const objetivo = evento.target;
      if (objetivo.hasAttribute("data-ac-grupo-todos")) {
        const grupo = objetivo.closest("[data-ac-grupo]");
        grupo.querySelectorAll('input[name="agentes"]').forEach((c) => {
          if (!c.closest("[data-ac-agente]").hidden) c.checked = objetivo.checked;
        });
      }
      refrescar();
    });

    selector.querySelectorAll("[data-ac-marcar]").forEach((boton) => {
      boton.addEventListener("click", () => {
        const marcar = boton.getAttribute("data-ac-marcar") === "todos";
        casillas().forEach((c) => {
          if (!c.closest("[data-ac-agente]").hidden) c.checked = marcar;
        });
        refrescar();
      });
    });

    if (buscador) {
      buscador.addEventListener("input", () => {
        const consulta = normalizar(buscador.value);
        grupos.forEach((grupo) => {
          let visibles = 0;
          grupo.querySelectorAll("[data-ac-agente]").forEach((etiqueta) => {
            const coincide = !consulta || normalizar(etiqueta.getAttribute("data-ac-agente")).includes(consulta);
            etiqueta.hidden = !coincide;
            if (coincide) visibles += 1;
          });
          grupo.hidden = Boolean(consulta) && visibles === 0;
        });
      });
    }

    if (campoChats) campoChats.addEventListener("input", actualizarResumen);
    const alCambiarModo = () => {
      if (campoChats) campoChats.disabled = modoCantidad() !== "fija";
      actualizarResumen();
    };
    if (cantidad) cantidad.addEventListener("change", alCambiarModo);
    alCambiarModo();
    iniciarConteo();
    refrescar();
  }

  const MOTIVOS_DESCARTE = {
    sin_interaccion: "sin interacción agente-cliente",
    sin_respuesta_escrita: "sin respuesta escrita del agente",
    llamada: "llamadas",
  };

  function iniciarConteo() {
    const boton = document.querySelector("[data-ac-contar]");
    const salida = document.querySelector("[data-ac-conteo]");
    if (!boton || !salida) return;
    const porTanda = parseInt(boton.getAttribute("data-ac-tanda"), 10) || 30;

    function mostrarAviso(texto) {
      salida.hidden = false;
      salida.replaceChildren();
      const p = document.createElement("p");
      p.className = "small";
      p.textContent = texto;
      salida.appendChild(p);
    }

    async function pedir(url, datos) {
      const respuesta = await fetch(url, { method: "POST", body: datos });
      const json = await respuesta.json();
      if (!respuesta.ok || json.error) throw new Error(json.error || "No se pudieron contar los chats.");
      return json;
    }

    function pintar(fila, estado) {
      const descartes = Object.entries(estado.motivos)
        .map(([motivo, n]) => n + " " + (MOTIVOS_DESCARTE[motivo] || motivo))
        .concat(estado.noLeidos ? [estado.noLeidos + " no se pudieron leer"] : []);
      const valores = [
        estado.nombre,
        estado.chats + (estado.listando ? "…" : ""),
        estado.yaAuditados,
        estado.listando ? "listando chats…" : estado.analizados + " de " + estado.ids.length + (estado.analizados < estado.ids.length ? "…" : ""),
        estado.auditables,
        descartes.join(" · ") || "—",
      ];
      valores.forEach((valor, i) => {
        fila.cells[i].textContent = valor;
      });
    }

    // Guarda la cantidad elegida para un agente y lo marca; se pueden combinar varios agentes del conteo.
    // El lote se crea con «Crear lote».
    function prepararLote(formulario, agenteId, cantidad, boton) {
      const tope = parseInt(formulario.querySelector("[data-ac-chats]").getAttribute("max"), 10) || cantidad;
      let caja = formulario.querySelector("[data-ac-cantidades]");
      if (!caja) {
        caja = document.createElement("div");
        caja.setAttribute("data-ac-cantidades", "");
        formulario.appendChild(caja);
      }
      if (!caja.children.length) {
        // Primer botón tras el conteo: el lote parte solo con este agente.
        formulario.querySelectorAll('input[name="agentes"]').forEach((c) => {
          c.checked = false;
        });
      }
      let campo = caja.querySelector('[data-ac-chats-agente="' + agenteId + '"]');
      if (!campo) {
        campo = document.createElement("input");
        campo.type = "hidden";
        campo.name = "chats_agente_" + agenteId;
        campo.setAttribute("data-ac-chats-agente", agenteId);
        caja.appendChild(campo);
      }
      campo.value = Math.min(cantidad, tope);
      if (modoCantidad() === "todos") {
        // «Todos los chats» ignora las cantidades por agente.
        const opcion = formulario.querySelector('input[name="modo_cantidad"][value="muestra"]');
        opcion.checked = true;
        opcion.dispatchEvent(new Event("change", { bubbles: true }));
      }
      const casilla = Array.from(formulario.querySelectorAll('input[name="agentes"]')).find((c) => c.value === agenteId);
      if (casilla) {
        casilla.checked = true;
        casilla.dispatchEvent(new Event("change", { bubbles: true }));
      }
      boton.closest(".actions").querySelectorAll("button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === boton));
      });
    }

    // La misma fórmula que motor.muestra_recomendada (446 auditables → 80 chats).
    const muestraBase = parseInt(document.querySelector("[data-ac-cantidad]").getAttribute("data-ac-muestra-base"), 10);
    function muestraRecomendada(total) {
      return Math.ceil((muestraBase * total) / (muestraBase + total - 1));
    }

    function botonAuditar(fila, formulario, agenteId, cantidad) {
      if (!cantidad) return;
      const acciones = document.createElement("div");
      acciones.className = "actions";
      const crear = (texto, n, titulo) => {
        const boton = document.createElement("button");
        boton.type = "button";
        boton.className = "btn secondary";
        boton.textContent = texto;
        boton.title = titulo + " El lote se crea al pulsar «Crear lote».";
        boton.setAttribute("aria-pressed", "false");
        boton.addEventListener("click", () => prepararLote(formulario, agenteId, n, boton));
        acciones.appendChild(boton);
      };
      const muestra = muestraRecomendada(cantidad);
      if (muestra < cantidad) {
        const ahorro = Math.round((1 - muestra / cantidad) * 100);
        crear("Muestra de " + muestra + " (−" + ahorro + " % de IA)", muestra,
          "Audita " + muestra + " chats al azar: la nota media sale casi igual que con los " + cantidad + ".");
      }
      crear("Auditar estos " + cantidad, cantidad, "Audita todos sus chats auditables.");
      fila.cells[6].replaceChildren(acciones);
    }

    boton.addEventListener("click", async () => {
      const formulario = boton.closest("form");
      const agentes = Array.from(formulario.querySelectorAll('input[name="agentes"]:checked'));
      if (!agentes.length) {
        mostrarAviso("Marca al menos un agente para contar sus chats.");
        return;
      }
      boton.disabled = true;
      const cantidades = formulario.querySelector("[data-ac-cantidades]");
      if (cantidades && cantidades.children.length) {
        cantidades.replaceChildren();
        formulario.querySelector("[data-ac-chats]").dispatchEvent(new Event("input", { bubbles: true }));
      }
      const tabla = document.createElement("table");
      tabla.className = "ac-conteo";
      const cabecera = tabla.createTHead().insertRow();
      ["Agente", "Chats en el período", "Ya auditados", "Analizados", "Auditables", "No cuentan", ""].forEach((t) => {
        const th = document.createElement("th");
        th.textContent = t;
        cabecera.appendChild(th);
      });
      const cuerpo = tabla.createTBody();
      const nota = document.createElement("p");
      nota.className = "small";
      nota.textContent = "Se leen todos los chats del agente y se aplican las reglas de los lotes: no cuentan los ya auditados, las llamadas, los chats sin respuesta escrita del agente ni los que no tuvieron interacción real agente-cliente (por ejemplo, atendidos solo por el bot). No se guarda nada. Usa los botones de cada fila para dejar el formulario listo (puedes elegir uno en cada agente; cada uno se audita con su cantidad): «Muestra» audita al azar los chats suficientes para una nota media fiable (unos ±10 puntos) y gasta mucha menos IA; «Auditar estos N» los audita todos; el lote solo se crea (y gasta IA) al pulsar «Crear lote».";
      salida.hidden = false;
      salida.replaceChildren(tabla, nota);

      try {
        // Un agente y un tramo por pedido: cada pedido debe terminar antes del límite del servidor.
        for (const casilla of agentes) {
          const fila = cuerpo.insertRow();
          for (let i = 0; i < 7; i += 1) fila.insertCell();
          const estado = {
            nombre: casilla.closest("[data-ac-agente]").textContent.trim(),
            chats: 0, yaAuditados: 0, ids: [], analizados: 0, auditables: 0, motivos: {}, noLeidos: 0, listando: true,
          };
          pintar(fila, estado);

          let pagina = 1;
          const vistos = new Set();
          while (pagina) {
            const datos = new FormData(formulario);
            datos.delete("agentes");
            datos.append("agentes", casilla.value);
            datos.append("pagina", pagina);
            const json = await pedir(boton.getAttribute("data-url"), datos);
            const tramo = json.agentes[0];
            estado.nombre = tramo.nombre;
            estado.yaAuditados += tramo.ya_auditados;
            tramo.ids.forEach((id) => {
              if (!vistos.has(id)) {
                vistos.add(id);
                estado.ids.push(id);
              }
            });
            estado.chats = estado.ids.length + estado.yaAuditados;
            pagina = tramo.siguiente_pagina;
            pintar(fila, estado);
          }
          estado.listando = false;
          pintar(fila, estado);

          for (let i = 0; i < estado.ids.length; i += porTanda) {
            const datos = new FormData();
            datos.append("agente_id", casilla.value);
            datos.append("agente_nombre", estado.nombre);
            estado.ids.slice(i, i + porTanda).forEach((id) => datos.append("ids", id));
            const json = await pedir(boton.getAttribute("data-url-analizar"), datos);
            estado.auditables += json.auditables.length;
            estado.noLeidos += json.no_leidos.length;
            Object.entries(json.motivos).forEach(([motivo, n]) => {
              estado.motivos[motivo] = (estado.motivos[motivo] || 0) + n;
            });
            estado.analizados = Math.min(estado.ids.length, i + porTanda);
            pintar(fila, estado);
          }
          botonAuditar(fila, formulario, casilla.value, estado.auditables);
        }
      } catch (error) {
        const aviso = document.createElement("p");
        aviso.className = "small";
        aviso.textContent = error.message || "No se pudieron contar los chats. Intenta de nuevo.";
        salida.appendChild(aviso);
      } finally {
        boton.disabled = false;
      }
    });
  }

  function esperar(segundos, alTick) {
    return new Promise((resolver) => {
      let restante = segundos;
      alTick(restante);
      const intervalo = setInterval(() => {
        restante -= 1;
        alTick(restante);
        if (restante <= 0) {
          clearInterval(intervalo);
          resolver();
        }
      }, 1000);
    });
  }

  function miles(n) {
    return String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  }

  // Mismo texto que la plantilla del lote: total, promedio por chat y detalle por paso.
  function textoConsumo(c) {
    const pasos = [["clasificacion", "motivo"], ["evaluacion", "evaluación"]]
      .filter(([paso]) => c[paso])
      .map(([paso, nombre]) => {
        const u = c[paso];
        return " · " + nombre + ": " + miles(u.entrada) + " de entrada y " + miles(u.salida) + " de salida" +
          (u.razonamiento ? " (" + miles(u.razonamiento) + " razonando)" : "") +
          (u.cache ? ", " + miles(u.cache) + " en caché" : "");
      });
    return "Consumo de IA: " + miles(c.total) + " tokens en " + c.chats + " chats · ~" + miles(c.por_chat) + " por chat" +
      pasos.join("") + ".";
  }

  // Pinta progreso y consumo de IA con la respuesta de un paso o del estado del lote.
  function pintarEstadoLote(datos) {
    const barra = document.querySelector("[data-ac-progreso] progress");
    const textoProgreso = document.querySelector("[data-ac-progreso-texto]");
    const consumo = document.querySelector("[data-ac-consumo]");
    const p = datos.progreso;
    if (p && barra && textoProgreso) {
      barra.max = p.total || 1;
      barra.value = p.auditados;
      textoProgreso.textContent =
        p.auditados + " / " + p.total + " auditados · " + p.pendientes + " pendientes · " + p.errores + " errores";
    }
    if (consumo && datos.consumo) {
      consumo.textContent = textoConsumo(datos.consumo);
      consumo.hidden = false;
    }
  }

  // Lote en la cola: lo procesa el servidor, así que la página consulta su estado cada 30 s.
  function iniciarSeguimiento() {
    const zona = document.querySelector("[data-ac-seguir]");
    if (!zona) return;
    const url = zona.getAttribute("data-ac-seguir");
    async function consultar() {
      if (document.hidden) return;
      try {
        const respuesta = await fetch(url, { headers: { Accept: "application/json" } });
        if (!respuesta.ok) return;
        const datos = await respuesta.json();
        pintarEstadoLote(datos);
        if (["completado", "con_errores"].includes(datos.estado) && datos.progreso && !datos.progreso.pendientes) {
          window.location.reload();  // terminó: se recarga para mostrar resultados y exportes
        }
      } catch (error) {
        // Un fallo de red no importa: se vuelve a consultar en el siguiente intervalo.
      }
    }
    window.setInterval(consultar, 30000);
  }

  function iniciarProcesamiento() {
    const botonProcesar = document.querySelector("[data-ac-procesar]");
    if (!botonProcesar) return;
    const botonPausar = document.querySelector("[data-ac-pausar]");
    const formularioPaso = document.querySelector("[data-ac-paso-form]");
    const textoMensaje = document.querySelector("[data-ac-mensaje]");
    const estado = document.querySelector("[data-ac-estado]");
    const url = botonProcesar.getAttribute("data-url");
    let pausado = false;
    let enCurso = false;

    function mostrarProgreso(datos) {
      pintarEstadoLote(datos);
      if (datos.mensaje) textoMensaje.textContent = datos.mensaje;
    }

    function terminar(recargar) {
      enCurso = false;
      botonProcesar.disabled = false;
      botonPausar.hidden = true;
      if (formularioPaso) formularioPaso.hidden = false;
      if (recargar) window.location.reload();
    }

    async function procesar() {
      if (enCurso) return;
      enCurso = true;
      pausado = false;
      botonProcesar.disabled = true;
      botonPausar.hidden = false;
      if (formularioPaso) formularioPaso.hidden = true;
      if (estado) estado.textContent = "Procesando…";

      // Un corte del servidor (p. ej. 504 por tiempo) no detiene el lote: se reintenta unas veces.
      const MAX_FALLOS_SEGUIDOS = 4;
      const ESPERA_TRAS_FALLO = 20;
      let fallosSeguidos = 0;
      while (!pausado) {
        let datos;
        try {
          const respuesta = await fetch(url, {
            method: "POST",
            headers: { Accept: "application/json" },
            credentials: "same-origin",
          });
          if (!respuesta.ok) throw new Error("HTTP " + respuesta.status);
          datos = await respuesta.json();
          if (!datos || typeof datos !== "object") throw new Error("respuesta vacía");
          fallosSeguidos = 0;
        } catch (error) {
          fallosSeguidos += 1;
          if (fallosSeguidos >= MAX_FALLOS_SEGUIDOS) {
            textoMensaje.textContent = "No se pudo avanzar el lote (" + error.message + "). Vuelve a intentarlo.";
            terminar(false);
            return;
          }
          await esperar(ESPERA_TRAS_FALLO, (s) => {
            textoMensaje.textContent =
              "El servidor no respondió (" + error.message + "). Reintento " + fallosSeguidos + " de " +
              (MAX_FALLOS_SEGUIDOS - 1) + " en " + Math.max(s, 0) + " s.";
          });
          continue;
        }

        mostrarProgreso(datos);
        if (datos.accion === "fin" || datos.estado === "limite_diario") {
          terminar(true);
          return;
        }
        if (datos.accion === "error" || datos.accion === "configuracion") {
          terminar(false);
          return;
        }
        if (datos.esperar_segundos > 0) {
          const base = datos.mensaje || "Esperando al proveedor de IA";
          await esperar(datos.esperar_segundos, (s) => {
            textoMensaje.textContent = base + " Reintento en " + Math.max(s, 0) + " s.";
          });
        }
      }
      textoMensaje.textContent = "En pausa. Puedes retomarlo cuando quieras.";
      if (estado) estado.textContent = "En pausa";
      terminar(false);
    }

    botonProcesar.addEventListener("click", procesar);
    botonPausar.addEventListener("click", () => {
      pausado = true;
      botonPausar.disabled = true;
      textoMensaje.textContent = "Pausando al terminar el paso actual…";
      setTimeout(() => {
        botonPausar.disabled = false;
      }, 500);
    });
  }

  function iniciarRevisor() {
    const campo = document.querySelector("[data-ac-revisor]");
    if (!campo) return;
    const clave = "auditoria-chats-revisor";
    try {
      if (!campo.value) campo.value = window.localStorage.getItem(clave) || "";
    } catch (error) {
      /* almacenamiento no disponible */
    }
    campo.form.addEventListener("submit", () => {
      try {
        window.localStorage.setItem(clave, campo.value.trim());
      } catch (error) {
        /* almacenamiento no disponible */
      }
    });
  }

  // Revisión de un chat: resalta lo que el revisor corrigió respecto de la IA y cuenta los cambios.
  function iniciarRevision() {
    const formulario = document.querySelector("[data-ac-form-revision]");
    if (!formulario) return;
    const contador = formulario.querySelector("[data-ac-cambios]");
    const refrescar = () => {
      let cambios = 0;
      formulario.querySelectorAll("[data-ac-verif]").forEach((fila) => {
        const elegido = fila.querySelector("input[type=radio]:checked");
        const cambiada = Boolean(elegido) && elegido.value !== fila.dataset.original;
        fila.classList.toggle("is-cambiada", cambiada);
        if (cambiada) cambios += 1;
      });
      if (contador) contador.textContent = cambios ? cambios + (cambios === 1 ? " corrección" : " correcciones") : "";
    };
    formulario.addEventListener("change", refrescar);
    refrescar();
  }

  // Evidencias (m3, m5…): llevan al mensaje dentro de la conversación y lo resaltan un momento.
  function iniciarEvidencias() {
    const caja = document.querySelector(".ac-transcripcion");
    if (!caja) return;
    document.addEventListener("click", (evento) => {
      const enlace = evento.target.closest("a[data-ac-evidencia]");
      if (!enlace) return;
      const mensaje = document.getElementById(enlace.getAttribute("href").slice(1));
      if (!mensaje || !caja.contains(mensaje)) return;
      evento.preventDefault();
      const desde = mensaje.getBoundingClientRect().top - caja.getBoundingClientRect().top + caja.scrollTop;
      const destino = desde - (caja.clientHeight - mensaje.offsetHeight) / 2;
      caja.scrollTo({ top: Math.max(0, destino), behavior: "smooth" });
      if (window.matchMedia("(max-width: 900px)").matches) caja.scrollIntoView({ block: "start", behavior: "smooth" });
      mensaje.classList.add("is-destacado");
      setTimeout(() => mensaje.classList.remove("is-destacado"), 2000);
    });
  }

  // Atajos de periodo al crear un lote: rellenan «Desde» y «Hasta» (se pueden ajustar a mano).
  function fechaIso(fecha) {
    const dos = (n) => String(n).padStart(2, "0");
    return fecha.getFullYear() + "-" + dos(fecha.getMonth() + 1) + "-" + dos(fecha.getDate());
  }

  function calcularRango(clave, hoy) {
    const dia = new Date(hoy.getFullYear(), hoy.getMonth(), hoy.getDate());
    const sumar = (fecha, dias) => new Date(fecha.getFullYear(), fecha.getMonth(), fecha.getDate() + dias);
    const lunes = sumar(dia, -((dia.getDay() + 6) % 7));
    switch (clave) {
      case "semana_anterior":
        return [sumar(lunes, -7), sumar(lunes, -1)];
      case "semana_actual":
        return [lunes, dia];
      case "ultimos_7":
        return [sumar(dia, -6), dia];
      case "ultimos_15":
        return [sumar(dia, -14), dia];
      case "mes_anterior":
        return [new Date(dia.getFullYear(), dia.getMonth() - 1, 1), new Date(dia.getFullYear(), dia.getMonth(), 0)];
      case "mes_actual":
        return [new Date(dia.getFullYear(), dia.getMonth(), 1), dia];
      default:
        return null;
    }
  }

  function iniciarRangos() {
    const contenedor = document.querySelector("[data-ac-rangos]");
    const desde = document.getElementById("ac-fecha-inicio");
    const hasta = document.getElementById("ac-fecha-fin");
    if (!contenedor || !desde || !hasta) return;
    const botones = Array.from(contenedor.querySelectorAll("[data-ac-rango]"));
    botones.forEach((boton) => {
      boton.setAttribute("aria-pressed", "false");
      boton.addEventListener("click", () => {
        const rango = calcularRango(boton.getAttribute("data-ac-rango"), new Date());
        if (!rango) return;
        desde.value = fechaIso(rango[0]);
        hasta.value = fechaIso(rango[1]);
        botones.forEach((otro) => otro.setAttribute("aria-pressed", String(otro === boton)));
      });
    });
    [desde, hasta].forEach((campo) =>
      campo.addEventListener("input", () => botones.forEach((b) => b.setAttribute("aria-pressed", "false")))
    );
  }

  if (typeof window !== "undefined") window.AuditoriaChatsRangos = { calcularRango, fechaIso };

  // Enlace con Análisis de llamadas: muestra el nombre de Multiadmin de cada agente marcado y deja cambiarlo.
  function iniciarEnlaces() {
    const panel = document.querySelector("[data-ac-enlaces]");
    if (!panel) return;
    const formulario = panel.closest("form");
    const boton = panel.querySelector("[data-ac-enlaces-buscar]");
    const estado = panel.querySelector("[data-ac-enlaces-estado]");
    const vacio = panel.querySelector("[data-ac-enlaces-vacio]");
    const filas = Array.from(panel.querySelectorAll("[data-ac-enlace-fila]"));
    const llamadas = formulario.querySelector('input[type="checkbox"][name="incluir_llamadas"]');
    const desde = document.getElementById("ac-fecha-inicio");
    const hasta = document.getElementById("ac-fecha-fin");
    let rangoBuscado = "";
    let buscando = false;

    function marcados() {
      return new Set(
        Array.from(formulario.querySelectorAll('input[name="agentes"]:checked')).map((c) => c.value)
      );
    }

    function rangoActual() {
      return (desde ? desde.value : "") + "|" + (hasta ? hasta.value : "");
    }

    function refrescar() {
      panel.hidden = Boolean(llamadas && !llamadas.checked);
      const ids = marcados();
      filas.forEach((fila) => {
        fila.hidden = !ids.has(fila.getAttribute("data-ac-enlace-fila"));
      });
      if (vacio) vacio.hidden = ids.size > 0;
      if (!panel.hidden && ids.size > 0 && rangoBuscado !== rangoActual()) buscar();
    }

    function etiqueta(nombre, conteo) {
      return conteo ? nombre + " (" + conteo + (conteo === 1 ? " llamada)" : " llamadas)") : nombre;
    }

    function aplicar(datos) {
      const conteos = datos.llamadas || {};
      const origenes = datos.origenes || {};
      filas.forEach((fila) => {
        const id = fila.getAttribute("data-ac-enlace-fila");
        const select = fila.querySelector("[data-ac-enlace-select]");
        const previo = fila.querySelector("[data-ac-enlace-previo]");
        const origen = fila.querySelector("[data-ac-enlace-origen]");
        const enlace = (datos.enlaces || {})[id] || { nombre: "", origen: "", otros: [] };
        const valor = select.hasAttribute("data-ac-tocado") ? select.value : enlace.nombre;
        const primera = select.options[0];
        select.replaceChildren(primera);
        (datos.opciones || []).forEach((nombre) => select.add(new Option(etiqueta(nombre, conteos[nombre]), nombre)));
        select.value = valor;
        previo.value = enlace.nombre;
        if (!select.hasAttribute("data-ac-tocado")) {
          let texto = origenes[enlace.origen] || "";
          if (enlace.otros && enlace.otros.length) texto += " · también: " + enlace.otros.join(", ");
          if (enlace.nombre && !conteos[enlace.nombre]) texto += " · sin llamadas en estos días";
          origen.textContent = texto;
        }
      });
    }

    async function buscar() {
      if (buscando) return;
      buscando = true;
      rangoBuscado = rangoActual();
      boton.disabled = true;
      estado.textContent = "Buscando nombres en Análisis de llamadas…";
      try {
        const params = new URLSearchParams({ fecha_inicio: desde.value, fecha_fin: hasta.value });
        const respuesta = await fetch(panel.getAttribute("data-url") + "?" + params.toString(), {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
        });
        if (!respuesta.ok) throw new Error("HTTP " + respuesta.status);
        const datos = await respuesta.json();
        aplicar(datos);
        const total = Object.keys(datos.llamadas || {}).length;
        estado.textContent = datos.error
          ? datos.error + " Se muestran solo los enlaces ya registrados."
          : total + (total === 1 ? " nombre encontrado" : " nombres encontrados") + " en las llamadas de los últimos días del periodo.";
      } catch (error) {
        rangoBuscado = "";
        estado.textContent = "No se pudieron buscar los nombres (" + error.message + "). Vuelve a intentarlo.";
      } finally {
        buscando = false;
        boton.disabled = false;
      }
    }

    panel.addEventListener("change", (evento) => {
      const select = evento.target.closest("[data-ac-enlace-select]");
      if (!select) return;
      select.setAttribute("data-ac-tocado", "");
      const origen = select.closest("tr").querySelector("[data-ac-enlace-origen]");
      origen.textContent = select.value ? "Elegido a mano" : "Sin enlace (elegido a mano)";
    });
    boton.addEventListener("click", () => {
      rangoBuscado = "";
      buscar();
    });
    // «Todos», «Ninguno» y los atajos de periodo cambian las casillas o fechas sin evento «change».
    formulario.addEventListener("change", () => setTimeout(refrescar, 0));
    formulario.addEventListener("click", () => setTimeout(refrescar, 0));
    refrescar();
  }

  // Informe del lote: el botón abre la impresión del navegador («Guardar como PDF»).
  function iniciarImpresion() {
    document.querySelectorAll("[data-ac-imprimir]").forEach((boton) => {
      boton.addEventListener("click", () => window.print());
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    iniciarSelector();
    iniciarProcesamiento();
    iniciarSeguimiento();
    iniciarRevisor();
    iniciarRevision();
    iniciarEvidencias();
    iniciarImpresion();
    iniciarRangos();
    iniciarEnlaces();
  });
})();
