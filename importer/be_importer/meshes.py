"""Convert DirectX .x meshes into Android BEM1 binary meshes (.bem).

BEM1 binary layout (little-endian):
  magic: b'BEM1'
  nodes: u16 count, then [{name: str16, parent: i16, local_mat: f32[16]}]
  meshes: u16 count, then [{
    name: str16, node: i16,
    mats: u16 count, [{rgba: f32[4], tex_stem: str16}],
    verts: u16 count, [{pos: f32[3], nrm: f32[3], uv: f32[2]}],
    submeshes: u16 count, [{mat_idx: u16, idx_count: u32, indices: u16[idx_count]}],
    bones: u16 count, [{node: i16, offset_mat: f32[16], w_count: u16, [{vert: u16, weight: f32}]}]
  }]
  tracks: u16 count, then [{
    node: i16, type: u8 (0=quat4, 1=scale3, 2=pos3), key_count: u16,
    keys: [{tick: u32, values: f32[4 if type==0 else 3]}]
  }]
"""

from __future__ import annotations

import collections
import os
import struct
from pathlib import Path
from typing import Dict, List, Tuple, Union

from .xfile import XNode, parse_x, walk_x

_IDENTITY_MAT = [
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
]


def _pack_str(text: str) -> bytes:
    encoded = text.encode("utf-8")
    return struct.pack("<H", len(encoded)) + encoded


def convert_x_to_bem(src_path: Union[str, Path], dst_path: Union[str, Path]) -> Dict[str, int]:
    """Convert one .x mesh to .bem, preserving UVs, skinning, animations, and WayPoints order."""
    src = Path(src_path)
    dst = Path(dst_path)
    root = parse_x(src)

    nodes: List[Tuple[str, int, List[float]]] = []
    meshes: List[Tuple[XNode, int]] = []
    tracks: List[Tuple[int, int, List[Tuple[int, List[float]]]]] = []
    global_mats: Dict[str, XNode] = {}

    for node in walk_x(root):
        if node.type == "Material" and node.name:
            global_mats[node.name] = node

    def collect(node: XNode, parent_idx: int) -> None:
        for child in node.kids:
            if child.type == "Frame":
                mat = next(
                    (c.data for c in child.kids if c.type == "FrameTransformMatrix"),
                    _IDENTITY_MAT,
                )
                nodes.append((child.name, parent_idx, [float(v) for v in mat]))
                collect(child, len(nodes) - 1)
            elif child.type == "Mesh":
                if node.type != "Frame":
                    nodes.append((child.name, -1, list(_IDENTITY_MAT)))
                    meshes.append((child, len(nodes) - 1))
                else:
                    meshes.append((child, parent_idx))

    collect(root, -1)

    node_index: Dict[str, int] = {}
    for idx, (name, _, _) in enumerate(nodes):
        node_index.setdefault(name, idx)

    parts: List[bytes] = [b"BEM1", struct.pack("<H", len(nodes))]
    for name, parent, mat in nodes:
        parts.append(_pack_str(name) + struct.pack("<h16f", parent, *mat))

    parts.append(struct.pack("<H", len(meshes)))
    total_verts = 0
    total_tracks = 0
    missing_bones = 0
    missing_anim_targets = 0

    for mesh_node, ni in meshes:
        data = mesh_node.data
        nv = int(data[0])
        verts = [tuple(float(v) for v in data[1 + 3 * i : 4 + 3 * i]) for i in range(nv)]
        q = 1 + 3 * nv
        nf = int(data[q])
        q += 1
        faces: List[List[int]] = []
        for _ in range(nf):
            cnt = int(data[q])
            faces.append([int(v) for v in data[q + 1 : q + 1 + cnt]])
            q += 1 + cnt

        by_type = {child.type: child for child in mesh_node.kids}
        norm_faces = None
        norm_verts = None
        if "MeshNormals" in by_type:
            ndata = by_type["MeshNormals"].data
            nn = int(ndata[0])
            norm_verts = [tuple(float(v) for v in ndata[1 + 3 * i : 4 + 3 * i]) for i in range(nn)]
            nq = 1 + 3 * nn
            ncnt = int(ndata[nq])
            nq += 1
            norm_faces = []
            for _ in range(ncnt):
                c = int(ndata[nq])
                norm_faces.append([int(v) for v in ndata[nq + 1 : nq + 1 + c]])
                nq += 1 + c

        texcoords = (
            [float(v) for v in by_type["MeshTextureCoords"].data[1:]]
            if "MeshTextureCoords" in by_type
            else None
        )

        mats: List[XNode] = []
        face_mats = [0] * nf
        if "MeshMaterialList" in by_type:
            ml = by_type["MeshMaterialList"]
            m_count = int(ml.data[1])
            face_mats = [int(v) for v in ml.data[2 : 2 + m_count]]
            if len(face_mats) < nf:
                face_mats.extend([face_mats[-1]] * (nf - len(face_mats)))
            mats = [c for c in ml.kids if c.type == "Material"] + [
                global_mats[ref] for ref in ml.refs
            ]

        # Path meshes must run from entry (first point) to hole (last point).
        if "WayPoints" in src.name and nf == 1 and faces[0][0] > faces[0][-1]:
            faces = [faces[0][::-1]]
            if norm_faces:
                norm_faces = [norm_faces[0][::-1]]

        vert_map: Dict[Tuple[int, int], int] = {}
        out_verts: List[Tuple[float, ...]] = []
        src_indices: List[int] = []
        submeshes: Dict[int, List[int]] = collections.defaultdict(list)

        for fi, face in enumerate(faces):
            corners: List[int] = []
            for j, v_idx in enumerate(face):
                n_idx = norm_faces[fi][j] if norm_faces else -1
                key = (v_idx, n_idx)
                if key not in vert_map:
                    vert_map[key] = len(out_verts)
                    pos = verts[v_idx]
                    nrm = norm_verts[n_idx] if (norm_verts is not None and n_idx >= 0) else (0.0, 1.0, 0.0)
                    uv = (texcoords[2 * v_idx], texcoords[2 * v_idx + 1]) if texcoords else (0.0, 0.0)
                    out_verts.append(pos + nrm + uv)
                    src_indices.append(v_idx)
                corners.append(vert_map[key])
            for j in range(1, len(corners) - 1):
                submeshes[face_mats[fi]].extend((corners[0], corners[j], corners[j + 1]))

        if len(out_verts) >= 65536:
            raise ValueError(f"Mesh exceeds u16 vertex limit ({len(out_verts)}): {src}")

        parts.append(_pack_str(mesh_node.name) + struct.pack("<hH", ni, len(mats)))
        for mat_node in mats:
            tex_raw = next(
                (str(c.data[0]) for c in mat_node.kids if c.type == "TextureFilename"),
                "",
            )
            tex_stem = os.path.splitext(os.path.basename(tex_raw.replace("\\", "/")))[0]
            rgba = [float(v) for v in mat_node.data[:4]]
            parts.append(struct.pack("<4f", *rgba) + _pack_str(tex_stem))

        parts.append(struct.pack("<H", len(out_verts)))
        parts.append(b"".join(struct.pack("<8f", *v) for v in out_verts))

        parts.append(struct.pack("<H", len(submeshes)))
        for mat_id, idx_list in sorted(submeshes.items()):
            parts.append(
                struct.pack("<HI", mat_id, len(idx_list))
                + struct.pack(f"<{len(idx_list)}H", *idx_list)
            )

        skin_nodes = [c for c in mesh_node.kids if c.type == "SkinWeights"]
        parts.append(struct.pack("<H", len(skin_nodes)))
        back_map: Dict[int, List[int]] = collections.defaultdict(list)
        for out_i, orig_v in enumerate(src_indices):
            back_map[orig_v].append(out_i)

        for sk in skin_nodes:
            bone_name = str(sk.data[0])
            n_weights = int(sk.data[1])
            v_indices = [int(v) for v in sk.data[2 : 2 + n_weights]]
            weights = [float(v) for v in sk.data[2 + n_weights : 2 + 2 * n_weights]]
            offset_mat = [float(v) for v in sk.data[2 + 2 * n_weights : 18 + 2 * n_weights]]
            if len(offset_mat) != 16:
                raise ValueError(f"Invalid SkinWeights matrix in {src}")
            pairs = [(out_i, weight) for orig_v, weight in zip(v_indices, weights) for out_i in back_map[orig_v]]
            bone_idx = node_index.get(bone_name, -1)
            if bone_name not in node_index:
                missing_bones += 1
            parts.append(
                struct.pack("<h16fH", bone_idx, *offset_mat, len(pairs))
                + b"".join(struct.pack("<Hf", vi, w) for vi, w in pairs)
            )

        total_verts += len(out_verts)

    for anim_node in walk_x(root):
        if anim_node.type == "Animation":
            target = anim_node.refs[0] if anim_node.refs else ""
            target_idx = node_index.get(target, -1)
            for key_node in anim_node.kids:
                if key_node.type != "AnimationKey":
                    continue
                key_type = int(key_node.data[0])
                key_count = int(key_node.data[1])
                q = 2
                keys: List[Tuple[int, List[float]]] = []
                for _ in range(key_count):
                    tick = int(key_node.data[q])
                    val_cnt = int(key_node.data[q + 1])
                    vals = [float(v) for v in key_node.data[q + 2 : q + 2 + val_cnt]]
                    keys.append((tick, vals))
                    q += 2 + val_cnt
                tracks.append((target_idx, key_type, keys))
                total_tracks += 1
                if target not in node_index:
                    missing_anim_targets += 1

    parts.append(struct.pack("<H", len(tracks)))
    for target_idx, key_type, keys in tracks:
        parts.append(
            struct.pack("<hBH", target_idx, key_type, len(keys))
            + b"".join(struct.pack(f"<I{len(vals)}f", tick, *vals) for tick, vals in keys)
        )

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(b"".join(parts))

    return {
        "nodes": len(nodes),
        "meshes": len(meshes),
        "verts": total_verts,
        "tracks": total_tracks,
        "missing_bones": missing_bones,
        "missing_anim_targets": missing_anim_targets,
    }
