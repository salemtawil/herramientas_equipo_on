# =========================================
# CONFIGURACION MANUAL DE TURNOS
# EDITA SOLO ESTA SECCION CUANDO NECESITES
# AGREGAR, QUITAR O MOVER AGENTES
# =========================================

TURNOS_FIJOS = {
    "Mañana": [
        "Abrahan",
        "Alejandro",
        "Alvaro",
        "Andreina",
        "Simeon",
        "Diego",
        "Eva",
        "Homero",
        "Jolmarys",
        "Oscar Chirino",
        "Simon",
        "Caridad",
        "Maria",
        "Camila Paez",
        "Genessis Marin",
        "Nathali",
    ],
    "Noche": [
        "Antonio",
        "Zahra",
        "Rigoberto",
    ],
    "Tarde": [
        "Alex",
        "Ana",
        "Augusto",
        "Julio",
        "Valentina",
        "Luis",
        "Mary",
        "Maykro",
        "Michael",
        "Minerva",
        "Moises",
        "Paola",
        "Roberth",
        "Rolmer",
        
    ],
    "Admin": [
        "Andrea",
        "Angelo Gerrvasi",
        "Compinche",
        "Daniel",
        "Diana",
        "Erick",
        "Isabel",
        "Josue",
        "Karlos",
        "Leopoldo",
        "Nadia",
        "Rene",
        "Thiago",
    ],
    
    "Shift Leaders": [
        "Adriana",
        "Gaby",
        "Victoria",
    ],
    "Otros": [
        "Edilson",
        "Miguel",
    ],
}


def obtener_turnos_fijos():
    return TURNOS_FIJOS
