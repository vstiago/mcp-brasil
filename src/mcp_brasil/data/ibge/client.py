"""HTTP client for the IBGE API.

Ported from mcp-dadosbr/lib/tools/government.ts (executeIBGE function).
Extended with nomes and agregados endpoints.

Endpoints:
    - /v1/localidades/estados           → listar_estados
    - /v1/localidades/estados/{uf}/municipios → listar_municipios
    - /v1/localidades/regioes           → listar_regioes
    - /v2/censos/nomes/{nome}           → consultar_nome
    - /v2/censos/nomes/ranking          → ranking_nomes
    - /v3/agregados/{id}/periodos/...   → consultar_agregado
"""

from __future__ import annotations

import re
from typing import Any

from mcp_brasil._shared.http_client import http_get

from .constants import (
    AGREGADOS_URL,
    CNAE_URL,
    LOCALIDADES_URL,
    MALHAS_URL,
    NIVEIS_TERRITORIAIS,
    NOMES_URL,
)
from .schemas import (
    AgregadoValor,
    CnaeSecao,
    CnaeSubclasse,
    Estado,
    MalhaMetadados,
    Municipio,
    NomeConsulta,
    RankingResult,
    Regiao,
)


async def listar_estados() -> list[Estado]:
    """Fetch all 27 Brazilian states ordered by name.

    Ref: mcp-dadosbr executeIBGE("estados")
    """
    data = await http_get(f"{LOCALIDADES_URL}/estados", params={"orderBy": "nome"})
    return [
        Estado(
            id=e["id"],
            sigla=e["sigla"],
            nome=e["nome"],
            regiao=Regiao(**e["regiao"]),
        )
        for e in data
    ]


async def listar_municipios(uf: str) -> list[Municipio]:
    """Fetch municipalities for a given state.

    Ref: mcp-dadosbr executeIBGE("municipios_por_uf")

    Args:
        uf: 2-letter state code (e.g. "SP", "PI").
    """
    data = await http_get(
        f"{LOCALIDADES_URL}/estados/{uf.upper()}/municipios",
        params={"orderBy": "nome"},
    )
    return [Municipio(id=m["id"], nome=m["nome"]) for m in data]


async def listar_regioes() -> list[Regiao]:
    """Fetch the 5 Brazilian macro-regions.

    Ref: mcp-dadosbr executeIBGE("regioes")
    """
    data = await http_get(f"{LOCALIDADES_URL}/regioes")
    return [Regiao(**r) for r in data]


async def consultar_nome(nome: str) -> list[NomeConsulta]:
    """Fetch frequency over decades for a given name.

    API: GET /v2/censos/nomes/{nome}

    Args:
        nome: Name to query (e.g. "João").
    """
    data = await http_get(f"{NOMES_URL}/{nome}")
    return [NomeConsulta(**item) for item in data]


async def ranking_nomes(
    localidade: str | None = None,
    sexo: str | None = None,
) -> list[RankingResult]:
    """Fetch name ranking (top names in Brazil or in a locality).

    API: GET /v2/censos/nomes/ranking

    Args:
        localidade: IBGE code of state/municipality (optional).
        sexo: "M" or "F" to filter by gender (optional).
    """
    params: dict[str, str] = {}
    if localidade:
        params["localidade"] = localidade
    if sexo:
        params["sexo"] = sexo.upper()

    data = await http_get(f"{NOMES_URL}/ranking", params=params or None)
    return [RankingResult(**item) for item in data]


async def consultar_agregado(
    agregado_id: int,
    variavel_id: int,
    nivel: str = "estado",
    localidade: str = "all",
    periodos: str = "-6",
) -> list[AgregadoValor]:
    """Fetch aggregated data from IBGE (population, GDP, etc).

    API: GET /v3/agregados/{id}/periodos/{periodos}/variaveis/{variavel}

    Args:
        agregado_id: Aggregate research ID.
        variavel_id: Variable ID within the aggregate.
        nivel: Territorial level (pais, regiao, estado, municipio).
        localidade: Locality code or "all".
        periodos: Period spec (e.g. "-6" for last 6, "2020|2021", etc).
    """
    nivel_codigo = NIVEIS_TERRITORIAIS.get(nivel, "N3")
    localidades_param = f"{nivel_codigo}[{localidade}]"

    url = f"{AGREGADOS_URL}/{agregado_id}/periodos/{periodos}/variaveis/{variavel_id}"
    params = {"localidades": localidades_param}

    data: list[dict[str, Any]] = await http_get(url, params=params)

    resultados: list[AgregadoValor] = []
    for variavel in data:
        for resultado in variavel.get("resultados", []):
            for serie in resultado.get("series", []):
                loc = serie.get("localidade", {})
                for _periodo, valor in serie.get("serie", {}).items():
                    resultados.append(
                        AgregadoValor(
                            localidade_id=str(loc.get("id", "")),
                            localidade_nome=loc.get("nome", ""),
                            valor=valor,
                        )
                    )

    return resultados


async def listar_pesquisas() -> list[dict[str, Any]]:
    """Fetch list of available IBGE research/aggregates.

    API: GET /v3/agregados
    Returns top-level research IDs with their aggregate sub-IDs.
    """
    data: list[dict[str, Any]] = await http_get(AGREGADOS_URL)
    return data


def _malha_tipo(codigo: str) -> str:
    """Infer geographic entity type from IBGE code for the malha API path."""
    codigo = codigo.strip().upper()
    if codigo == "BR":
        return "paises"
    if len(codigo) == 1:
        return "regioes"
    if len(codigo) == 2:
        return "estados"
    return "municipios"


async def buscar_malha_metadados(codigo: str) -> MalhaMetadados:
    """Fetch geographic metadata for a region (state, municipality, etc).

    API: GET /v3/malhas/{tipo}/{codigo}/metadados

    Args:
        codigo: IBGE code (e.g. "35" for SP, "3550308" for São Paulo city).
    """
    tipo = _malha_tipo(codigo)
    raw: list[dict[str, Any]] = await http_get(f"{MALHAS_URL}/{tipo}/{codigo}/metadados")
    item: dict[str, Any] = raw[0] if isinstance(raw, list) and raw else raw  # type: ignore[assignment]

    centroide = item.get("centroide", {})
    bbox = item.get("regiao-limitrofe", [{}] * 2)
    area = item.get("area", {})

    return MalhaMetadados(
        id=str(item.get("id", codigo)),
        nivel_geografico=item.get("nivel-geografico", "Desconhecido"),
        centroide_lat=centroide.get("latitude", 0),
        centroide_lon=centroide.get("longitude", 0),
        area_km2=float(area.get("dimensao", 0)) if area.get("dimensao") else None,
        bbox_min_lon=bbox[0].get("longitude") if len(bbox) > 0 else None,
        bbox_min_lat=bbox[0].get("latitude") if len(bbox) > 0 else None,
        bbox_max_lon=bbox[1].get("longitude") if len(bbox) > 1 else None,
        bbox_max_lat=bbox[1].get("latitude") if len(bbox) > 1 else None,
    )


_CNAE_ENDPOINTS: dict[str, str] = {
    "secao": "secoes",
    "divisao": "divisoes",
    "grupo": "grupos",
    "classe": "classes",
    "subclasse": "subclasses",
}

_CNAE_NIVEIS_POR_DIGITOS: dict[int, str] = {
    2: "divisao",
    3: "grupo",
    5: "classe",
    7: "subclasse",
}

_CNAE_FORMATOS_MSG = (
    "Formatos aceitos: seção (1 letra, ex.: 'N'), divisão (2 dígitos, ex.: '81'), "
    "grupo (3 dígitos, ex.: '812'), classe (5 dígitos, ex.: '8122-2' ou '81222') "
    "ou subclasse (7 dígitos, ex.: '8122-2/00' ou '8122200')."
)


def _normalizar_codigo_cnae(codigo: str) -> tuple[str, str]:
    """Normalize CNAE code and infer its hierarchy level.

    Args:
        codigo: Raw CNAE code (e.g. "N", "81", "812", "8122-2", "6201-5/01").

    Returns:
        Tuple ``(nivel, codigo_normalizado)``.

    Raises:
        ValueError: If code is empty or does not match a valid CNAE format.
    """
    stripped = codigo.strip()
    if not stripped:
        raise ValueError(f"Código CNAE não pode ser vazio. {_CNAE_FORMATOS_MSG}")

    if len(stripped) == 1 and stripped.isascii() and stripped.isalpha():
        return ("secao", stripped.upper())

    clean = re.sub(r"[\s.\-/]", "", stripped)
    if not clean.isdigit():
        raise ValueError(f"Código CNAE inválido: '{codigo}'. {_CNAE_FORMATOS_MSG}")

    nivel = _CNAE_NIVEIS_POR_DIGITOS.get(len(clean))
    if nivel is None:
        raise ValueError(f"Código CNAE inválido: '{codigo}'. {_CNAE_FORMATOS_MSG}")

    return (nivel, clean)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _clean_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _parse_cnae_response(
    data: dict[str, Any],
    *,
    nivel: str,
    fallback_id: str,
) -> CnaeSubclasse:
    classe: dict[str, Any] = {}
    grupo: dict[str, Any] = {}
    divisao: dict[str, Any] = {}
    secao: dict[str, Any] = {}

    if nivel == "subclasse":
        classe = _as_dict(data.get("classe"))
        grupo = _as_dict(classe.get("grupo"))
        divisao = _as_dict(grupo.get("divisao"))
        secao = _as_dict(divisao.get("secao"))
    elif nivel == "classe":
        grupo = _as_dict(data.get("grupo"))
        divisao = _as_dict(grupo.get("divisao"))
        secao = _as_dict(divisao.get("secao"))
    elif nivel == "grupo":
        divisao = _as_dict(data.get("divisao"))
        secao = _as_dict(divisao.get("secao"))
    elif nivel == "divisao":
        secao = _as_dict(data.get("secao"))

    return CnaeSubclasse(
        id=str(data.get("id") or fallback_id),
        descricao=str(data.get("descricao") or ""),
        nivel=nivel,
        classe_id=str(classe.get("id") or ""),
        classe_descricao=str(classe.get("descricao") or ""),
        grupo_id=str(grupo.get("id") or ""),
        grupo_descricao=str(grupo.get("descricao") or ""),
        divisao_id=str(divisao.get("id") or ""),
        divisao_descricao=str(divisao.get("descricao") or ""),
        secao_id=str(secao.get("id") or ""),
        secao_descricao=str(secao.get("descricao") or ""),
        atividades=_clean_str_list(data.get("atividades")),
        observacoes=_clean_str_list(data.get("observacoes")),
    )


async def buscar_cnae(codigo: str) -> CnaeSubclasse | None:
    """Fetch CNAE entry at any hierarchy level (seção, divisão, grupo, classe, subclasse).

    API: GET /v2/cnae/{secoes|divisoes|grupos|classes|subclasses}/{codigo}

    Args:
        codigo: CNAE code in any format (e.g. "N", "81", "812", "8122-2", "6201-5/01").

    Returns:
        Parsed ``CnaeSubclasse`` with parent hierarchy, or ``None`` if not found.

    Raises:
        ValueError: If ``codigo`` does not match a valid CNAE format.
    """
    nivel, norm_codigo = _normalizar_codigo_cnae(codigo)
    endpoint = _CNAE_ENDPOINTS[nivel]
    data: Any = await http_get(f"{CNAE_URL}/{endpoint}/{norm_codigo}")
    if not isinstance(data, dict) or not data:
        return None
    return _parse_cnae_response(data, nivel=nivel, fallback_id=norm_codigo)


async def buscar_cnae_subclasse(codigo: str) -> CnaeSubclasse | None:
    """Fetch CNAE subclass details with full hierarchy.

    API: GET /v2/cnae/subclasses/{codigo}

    Args:
        codigo: CNAE subclass code (e.g. "9430800", "6201501", "6201-5/01").

    Returns:
        Parsed ``CnaeSubclasse`` or ``None`` when the API returns an empty response.
    """
    norm = re.sub(r"[\s.\-/]", "", codigo)
    if not norm:
        return None
    data: Any = await http_get(f"{CNAE_URL}/subclasses/{norm}")
    if not isinstance(data, dict) or not data:
        return None
    return _parse_cnae_response(data, nivel="subclasse", fallback_id=norm)


async def listar_cnae_secoes() -> list[CnaeSecao]:
    """Fetch all 21 CNAE sections (top-level classification).

    API: GET /v2/cnae/secoes
    """
    data: list[dict[str, Any]] = await http_get(f"{CNAE_URL}/secoes")
    return [CnaeSecao(id=s["id"], descricao=s["descricao"]) for s in data]
