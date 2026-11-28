"""Siembra datos SINTÉTICOS completos para la demo del docente: 5 hogares, 5 madres, 15 menores
ficticios, 2 psicólogos, 3 defensores y 2 nutricionistas, con documentos, fotos de inventario y
foto de perfil para cada adulto.

ADVERTENCIA: todos los nombres, cédulas, TI y RC son 100% inventados por este script (no
corresponden a personas reales). NUNCA correr con datos reales de menores, madres sustitutas o
profesionales (regla del proyecto). Pensado para ejecutarse UNA VEZ contra el entorno apuntado
por las variables de entorno activas (`DATABASE_URL`, `ARCHIVOS_DIR`, `ARCHIVOS_CLAVE_MAESTRA`):
en el VPS, correrlo con las mismas variables que usa el backend en Dokploy (p. ej. por SSH con
`docker exec` en el contenedor, o la consola que ofrezca Dokploy), nunca desde esta máquina local
apuntando sin querer a producción.

Seguro de reintentar: cada usuario (madre/profesional) se busca primero por email; si ya existe,
no se duplica ni se le vuelven a crear hogar/menores/documentos (se asume que esa parte ya quedó
sembrada en una corrida anterior).

Uso:
    python scripts/sembrar_demo_completo.py
"""
import random
import sys
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from fpdf import FPDF  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.database import get_engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.modules.auth.application import subir_mi_foto  # noqa: E402
from app.modules.auth.models import Usuario  # noqa: E402
from app.modules.asignaciones.models import Asignacion  # noqa: E402
from app.modules.documentos.application import aprobar_documento, crear_documento, enviar_documento  # noqa: E402
from app.modules.ia.application import indexar_fragmentos  # noqa: E402
from app.modules.inventario.application import subir_foto_item  # noqa: E402
from app.modules.inventario.models import InventarioItem  # noqa: E402
from app.modules.madres.application import actualizar_mi_firma  # noqa: E402
from app.modules.madres.models import MadreSustituta  # noqa: E402
from app.modules.menores.models import Menor, MenorFamiliar, PermisoExpediente  # noqa: E402
from app.modules.profesionales.models import MenorProfesional, Profesional  # noqa: E402
from app.modules.zonas_hogares.models import HogarSustituto, Zona  # noqa: E402

random.seed(20261128)  # reproducible entre corridas

CLAVE_DEMO = "Demo2026Carpeta!"

NOMBRES_NINO = [
    "Camilo", "Andrés", "Julián", "Santiago", "Esteban", "Mateo", "Samuel", "Nicolás",
    "Sebastián", "David", "Daniel", "Felipe", "Jorge Luis", "Carlos Andrés", "Kevin",
]
NOMBRES_NINA = [
    "Valentina", "Luisa", "Mariana", "Camila", "Daniela", "Laura", "Sofía", "Juliana",
    "Paula", "Isabella", "Natalia", "Alejandra", "Gabriela", "Valeria", "Salomé",
]
NOMBRES_ADULTO_F = [
    "María Elena", "Rosa", "Gloria", "Esperanza", "Luz Dary", "Yolanda", "Nancy", "Flor",
    "Marleny", "Consuelo", "Ana Milena", "Sandra",
]
NOMBRES_ADULTO_M = [
    "Diego", "Álvaro", "Ricardo", "Fernando", "Gustavo", "Hernán", "William", "Jairo",
]
APELLIDOS = [
    "García", "Rodríguez", "Martínez", "López", "Gómez", "Díaz", "Hernández", "Pérez",
    "Sánchez", "Ramírez", "Torres", "Rojas", "Vargas", "Castro", "Ortiz", "Muñoz",
    "Jiménez", "Moreno", "Silva", "Mendoza", "Trujillo", "Cuéllar", "Perdomo", "Artunduaga",
]

_usados: set[str] = set()


def _numero(prefijo: str, digitos: int) -> str:
    while True:
        numero = prefijo + "".join(str(random.randint(0, 9)) for _ in range(digitos - len(prefijo)))
        if numero not in _usados:
            _usados.add(numero)
            return numero


def _cedula() -> str:
    return _numero("10", 10)  # cédula adulto, estilo Caquetá/Huila (ilustrativo, no oficial)


def _ti() -> str:
    return _numero("96", 11)  # tarjeta de identidad (7-17 años)


def _rc() -> str:
    return _numero("88", 11)  # registro civil (0-6 años)


def _telefono() -> str:
    return "3" + "".join(str(random.randint(0, 9)) for _ in range(9))


def _nombre_apellidos(nombres: list[str]) -> tuple[str, str]:
    return random.choice(nombres), f"{random.choice(APELLIDOS)} {random.choice(APELLIDOS)}"


def _foto_jpeg(etiqueta: str) -> bytes:
    """Imagen sintética simple (color sólido + variación), nunca una foto real."""
    color = (random.randint(60, 220), random.randint(60, 220), random.randint(60, 220))
    img = Image.new("RGB", (480, 480), color=color)
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _pdf_texto(titulo: str, lineas: list[str]) -> bytes:
    # fpdf2: con ancho 0, multi_cell usa "desde x hasta el margen derecho", no el ancho completo
    # de la página — sin `ln()` entre llamadas, la siguiente se queda sin espacio horizontal.
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.multi_cell(0, 10, titulo)
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 11)
    for linea in lineas:
        pdf.multi_cell(0, 8, linea)
        pdf.ln(1)
    salida = pdf.output()
    return bytes(salida)


def _obtener_o_crear_usuario(session: Session, email: str, rol: str) -> tuple[Usuario, bool]:
    usuario = session.scalar(select(Usuario).where(Usuario.email == email))
    if usuario is not None:
        return usuario, False
    usuario = Usuario(email=email, password_hash=hash_password(CLAVE_DEMO), rol=rol)
    session.add(usuario)
    session.flush()
    return usuario, True


def _crear_profesional(session: Session, email: str, cargo: str, especialidad: str | None) -> Profesional:
    rol_usuario = "defensor" if cargo == "defensor" else "profesional"
    usuario, nuevo = _obtener_o_crear_usuario(session, email, rol_usuario)
    if not nuevo:
        print(f"  ya existía {email}, omito")
        return session.scalar(select(Profesional).where(Profesional.usuario_id == usuario.id))
    nombres, apellidos = _nombre_apellidos(NOMBRES_ADULTO_F + NOMBRES_ADULTO_M)
    profesional = Profesional(
        usuario_id=usuario.id,
        nombres=nombres,
        apellidos=apellidos,
        cargo=cargo,
        especialidad=especialidad,
        numero_registro=_numero("RP-", 8),
        telefono=_telefono(),
    )
    session.add(profesional)
    session.flush()
    subir_mi_foto(session, usuario, _foto_jpeg(nombres))
    print(f"  creado profesional {email} ({cargo}) — {nombres} {apellidos}")
    return profesional


def sembrar() -> None:
    engine = get_engine()
    with Session(engine) as session:
        # --- Zonas -----------------------------------------------------------------
        print("Zonas:")
        zonas = []
        for nombre in ("Zona 1 - Florencia Centro", "Zona 2 - Florencia Sur"):
            zona = session.scalar(select(Zona).where(Zona.nombre == nombre))
            if zona is None:
                zona = Zona(nombre=nombre, descripcion="Zona de demo (datos sintéticos)")
                session.add(zona)
                session.flush()
                print(f"  creada {nombre}")
            else:
                print(f"  ya existía {nombre}")
            zonas.append(zona)

        # --- Profesionales -----------------------------------------------------------
        print("Profesionales:")
        psicologos = [
            _crear_profesional(session, f"psicologo{i+1}.demo@carpetaviva.local", "psicosocial", "Psicología")
            for i in range(2)
        ]
        nutricionistas = [
            _crear_profesional(session, f"nutricionista{i+1}.demo@carpetaviva.local", "nutricion", "Nutrición")
            for i in range(2)
        ]
        defensores = [
            _crear_profesional(session, f"defensor{i+1}.demo@carpetaviva.local", "defensor", None)
            for i in range(3)
        ]

        # --- Hogares + madres (5, repartidos 3/2 entre las 2 zonas) -------------------
        print("Hogares y madres:")
        hogares_madres: list[tuple[HogarSustituto, MadreSustituta, Usuario, bool]] = []
        reparto_zona = [0, 0, 0, 1, 1]
        for i in range(5):
            email_madre = f"madre{i+1}.demo@carpetaviva.local"
            usuario, nueva = _obtener_o_crear_usuario(session, email_madre, "madre")
            zona = zonas[reparto_zona[i]]
            if nueva:
                nombres, apellidos = _nombre_apellidos(NOMBRES_ADULTO_F)
                madre = MadreSustituta(
                    usuario_id=usuario.id,
                    nombres=nombres,
                    apellidos=apellidos,
                    numero_identificacion=_cedula(),
                    direccion=f"Barrio {random.choice(['La Esperanza', 'El Paraíso', 'Los Laureles', 'San Luis', 'Villa del Norte'])}, Florencia",
                    telefono=_telefono(),
                    estado_certificacion="vigente",
                )
                session.add(madre)
                session.flush()
                actualizar_mi_firma(session, usuario.id, f"firma-{nombres.lower().replace(' ', '-')}-{apellidos.split()[0].lower()}.png")
                subir_mi_foto(session, usuario, _foto_jpeg(nombres))
                hogar = HogarSustituto(zona_id=zona.id, madre_id=madre.id, capacidad_maxima=6, estado="activo", fecha_habilitacion=date(2025, 3, 1))
                session.add(hogar)
                session.flush()
                print(f"  creada madre {email_madre} ({nombres} {apellidos}) y su hogar en {zona.nombre}")
            else:
                madre = session.scalar(select(MadreSustituta).where(MadreSustituta.usuario_id == usuario.id))
                hogar = session.scalar(select(HogarSustituto).where(HogarSustituto.madre_id == madre.id))
                print(f"  ya existía {email_madre}, omito hogar/menores/documentos")
            hogares_madres.append((hogar, madre, usuario, nueva))

        # --- Inventario (2 ítems con foto por hogar nuevo) ----------------------------
        print("Inventario del hogar:")
        for hogar, madre, usuario_madre, nueva in hogares_madres:
            if not nueva:
                continue
            for descripcion, tipo, cantidad in (
                ("Camarote metálico de 2 puestos", "cama", 1),
                ("Juego de comedor de madera", "mueble", 1),
            ):
                item = InventarioItem(
                    hogar_id=hogar.id, tipo=tipo, descripcion=descripcion, cantidad=cantidad,
                    estado="bueno", registrado_por=usuario_madre.id, recibido=True,
                )
                session.add(item)
                session.flush()
                subir_foto_item(session, usuario_madre, item.id, _foto_jpeg(descripcion), "image/jpeg", "evidencia.jpg", True)
            print(f"  2 ítems con foto para el hogar de {madre.nombres}")

        # --- Menores (3 por hogar nuevo) ----------------------------------------------
        print("Menores y expedientes:")
        indice_psico = indice_nutri = indice_defensor = 0
        for hogar, madre, usuario_madre, nueva in hogares_madres:
            if not nueva:
                continue
            for _ in range(3):
                es_nina = random.random() < 0.5
                edad = random.choice([2, 4, 6, 7, 9, 11, 13, 15, 17])
                nacimiento = date.today() - timedelta(days=edad * 365 + random.randint(0, 300))
                if edad <= 6:
                    tipo_doc, numero_doc = "registro_civil", _rc()
                else:
                    tipo_doc, numero_doc = "tarjeta_identidad", _ti()
                nombres, apellidos = _nombre_apellidos(NOMBRES_NINA if es_nina else NOMBRES_NINO)
                menor = Menor(
                    nombres=nombres, apellidos=apellidos, fecha_nacimiento=nacimiento,
                    genero="femenino" if es_nina else "masculino",
                    tipo_documento=tipo_doc, numero_documento=numero_doc, estado_actual="activo",
                )
                session.add(menor)
                session.flush()

                psicologo = psicologos[indice_psico % len(psicologos)]
                nutricionista = nutricionistas[indice_nutri % len(nutricionistas)]
                defensor = defensores[indice_defensor % len(defensores)]
                indice_psico += 1
                indice_nutri += 1
                indice_defensor += 1

                session.add(Asignacion(
                    menor_id=menor.id, hogar_id=hogar.id, fecha_inicio=date(2026, random.randint(1, 10), random.randint(1, 27)),
                    estado="vigente", tipo_movimiento="ingreso", motivo="ingreso de demo (dato sintético)",
                    registrado_por=defensor.usuario_id,
                ))
                session.add(MenorProfesional(menor_id=menor.id, profesional_id=psicologo.id, rol_asignado="psicosocial"))
                session.add(MenorProfesional(menor_id=menor.id, profesional_id=nutricionista.id, rol_asignado="nutricion"))
                session.add(MenorProfesional(menor_id=menor.id, profesional_id=defensor.id, rol_asignado="defensor"))
                session.add(MenorFamiliar(
                    menor_id=menor.id, parentesco="madre",
                    nombres=f"{_nombre_apellidos(NOMBRES_ADULTO_F)[0]} {random.choice(APELLIDOS)}",
                    numero_identificacion=_cedula(), telefono=_telefono(),
                    direccion="Dirección no verificada (dato sintético)", estado_vital="vivo",
                    observaciones="Familiar biológico de demo, sin contacto reciente.",
                ))
                session.add(MenorFamiliar(
                    menor_id=menor.id, parentesco="padre",
                    nombres=f"{_nombre_apellidos(NOMBRES_ADULTO_M)[0]} {random.choice(APELLIDOS)}",
                    numero_identificacion=_cedula(), telefono=_telefono(),
                    direccion="Paradero desconocido (dato sintético)", estado_vital="desconocido",
                    observaciones=None,
                ))
                session.add(PermisoExpediente(
                    menor_id=menor.id, seccion="salud", usuario_id=usuario_madre.id,
                    otorgado_por=defensor.usuario_id, notas="Permiso de demo otorgado por el defensor asignado.",
                ))
                session.flush()

                # Documentos: identidad (foto), salud y psicosocial (sensibles, PDF), educación (PDF).
                doc_identidad = crear_documento(
                    session, usuario_madre, menor_id=menor.id, hogar_id=None, categoria="identidad",
                    titulo=f"Registro fotográfico de identidad — {nombres} {apellidos}",
                    contenido=_foto_jpeg(nombres), nombre_original="identidad.jpg", mime_type="image/jpeg",
                )
                doc_salud = crear_documento(
                    session, usuario_madre, menor_id=menor.id, hogar_id=None, categoria="salud",
                    titulo=f"Historial médico — {nombres} {apellidos}",
                    contenido=_pdf_texto(
                        f"Historial médico de {nombres} {apellidos}",
                        ["Documento sintético de prueba, sin datos reales.",
                         "Esquema de vacunación: al día.", "Sin alergias conocidas.",
                         f"Última consulta de control: {date.today() - timedelta(days=random.randint(10, 120))}."],
                    ),
                    nombre_original="historial_medico.pdf", mime_type="application/pdf",
                )
                doc_psico = crear_documento(
                    session, usuario_madre, menor_id=menor.id, hogar_id=None, categoria="psicosocial",
                    titulo=f"Informe psicosocial — {nombres} {apellidos}",
                    contenido=_pdf_texto(
                        f"Informe psicosocial de {nombres} {apellidos}",
                        ["Documento sintético de prueba, sin datos reales.",
                         "Adaptación al hogar sustituto: adecuada.",
                         "Próximo seguimiento psicosocial en 60 días."],
                    ),
                    nombre_original="informe_psicosocial.pdf", mime_type="application/pdf",
                )
                doc_edu = crear_documento(
                    session, usuario_madre, menor_id=menor.id, hogar_id=None, categoria="educacion",
                    titulo=f"Constancia escolar — {nombres} {apellidos}",
                    contenido=_pdf_texto(
                        f"Constancia escolar de {nombres} {apellidos}",
                        ["Documento sintético de prueba, sin datos reales.",
                         f"Grado: {random.choice(['Transición', 'Primero', 'Tercero', 'Quinto', 'Séptimo', 'Noveno'])}.",
                         "Asistencia regular, sin reportes disciplinarios."],
                    ),
                    nombre_original="constancia_escolar.pdf", mime_type="application/pdf",
                )
                # El psicólogo/defensor asignado aprueba salud y psicosocial; identidad y educación
                # quedan en revisión para mostrar también ese estado en la demo. "salud" nace en
                # borrador (la madre sí tiene permiso de esa sección), así que primero se envía.
                enviar_documento(session, usuario_madre, doc_salud.id)
                aprobar_documento(session, _usuario_de(session, psicologo), doc_salud.id)
                aprobar_documento(session, _usuario_de(session, defensor), doc_psico.id)
                for doc in (doc_identidad, doc_salud, doc_psico, doc_edu):
                    try:
                        indexar_fragmentos(session, documento_id=doc.id)
                    except Exception as exc:  # noqa: BLE001 - indexación es best-effort (p. ej. sin tesseract para fotos)
                        print(f"    (sin indexar {doc.categoria}: {exc})")

                print(f"  creado menor {nombres} {apellidos} ({tipo_doc} {numero_doc}) en hogar de {madre.nombres}")

        session.commit()
    print(f"\nListo. Contraseña de todas las cuentas nuevas creadas por este script: {CLAVE_DEMO}")


def _usuario_de(session: Session, profesional: Profesional) -> Usuario:
    return session.scalar(select(Usuario).where(Usuario.id == profesional.usuario_id))


if __name__ == "__main__":
    sembrar()
