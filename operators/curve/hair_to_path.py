import bmesh
import bpy
import heapq
import math

from mathutils import Vector

PAIR_COINCIDENCE_FRACTION = 0.5
PAIR_WELD_DISTANCE = 1.0e-5
PARAMETER_ITERATIONS = 10
PATH_ORDER = 5
RAIL_OFFSET = 0.5
REGULARIZATION = 1.0e-6
TILT_ITERATIONS = 4
TILT_WEIGHT_FLOOR = 0.02
TILT_REPORT_FRACTION = 0.20


def ordered(elements):
    return sorted(elements, key=lambda element: element.index)


def shell_islands(mesh):
    visited = set()
    islands = []
    for vertex in mesh.verts:
        if vertex in visited:
            continue
        stack = [vertex]
        component = []
        visited.add(vertex)
        while stack:
            current = stack.pop()
            component.append(current)
            for edge in current.link_edges:
                other = edge.other_vert(current)
                if other not in visited:
                    visited.add(other)
                    stack.append(other)
        islands.append(component)
    return islands


def boundary_cycle(component):
    edges = set()
    for vertex in component:
        edges.update(vertex.link_edges)
    boundary_edges = [edge for edge in ordered(edges) if len(edge.link_faces) == 1]
    if not boundary_edges:
        return None
    adjacency = {}
    for edge in boundary_edges:
        for vertex in edge.verts:
            adjacency.setdefault(vertex, []).append(edge)
    if set(len(entry) for entry in adjacency.values()) != {2}:
        return None
    start = boundary_edges[0]
    cycle = [start.verts[0]]
    previous = start.verts[0]
    current = start.verts[1]
    while current is not cycle[0]:
        cycle.append(current)
        following = None
        for edge in adjacency[current]:
            other = edge.other_vert(current)
            if other is not previous:
                following = other
                break
        if following is None:
            return None
        previous, current = current, following
        if len(cycle) > 2 * len(boundary_edges):
            return None
    return cycle


def opposite_edge(face, edge):
    if len(face.verts) != 4:
        return None
    marks = set(edge.verts)
    for other in face.edges:
        if not (set(other.verts) & marks):
            return other
    return None


def ring_roots(faces, edges):
    parent = {edge: edge for edge in edges}

    def root(item):
        while parent[item] is not item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for face in ordered(faces):
        for edge in ordered(face.edges):
            other = opposite_edge(face, edge)
            if other is None:
                continue
            low, high = root(edge), root(other)
            if low is not high:
                parent[low] = high
    return {edge: root(edge) for edge in edges}


def ring_colours(faces, roots):
    links = {}
    for face in ordered(faces):
        if len(face.verts) != 4:
            continue
        keys = []
        for edge in ordered(face.edges):
            key = roots[edge]
            if key not in keys:
                keys.append(key)
        if len(keys) != 2:
            continue
        links.setdefault(keys[0], set()).add(keys[1])
        links.setdefault(keys[1], set()).add(keys[0])
    colours = {}
    for seed in ordered(set(roots.values())):
        if seed in colours:
            continue
        colours[seed] = 0
        stack = [seed]
        while stack:
            current = stack.pop()
            for other in ordered(links.get(current, ())):
                if other not in colours:
                    colours[other] = 1 - colours[current]
                    stack.append(other)
    return colours


def across_edges(faces):
    edges = set()
    for face in faces:
        edges.update(face.edges)
    edges = ordered(edges)
    roots = ring_roots(faces, edges)
    colours = ring_colours(faces, roots)
    classes = {0: [], 1: []}
    for edge in edges:
        classes[colours[roots[edge]]].append(edge)
    groups = [len(edge_chains(classes[value])) for value in (0, 1)]
    return classes[0 if groups[0] > groups[1] else 1]


def edge_chains(edges):
    remaining = set(edges)
    groups = []
    while remaining:
        seed = ordered(remaining)[0]
        remaining.discard(seed)
        group = {seed}
        stack = [seed]
        while stack:
            current = stack.pop()
            for vertex in current.verts:
                for other in ordered(vertex.link_edges):
                    if other in remaining:
                        remaining.discard(other)
                        group.add(other)
                        stack.append(other)
        groups.append(group)
    return groups


def chain_path(group):
    counter = {}
    for edge in group:
        for vertex in edge.verts:
            counter[vertex] = counter.get(vertex, 0) + 1
    ends = [vertex for vertex, value in counter.items() if value == 1]
    if len(ends) == 2:
        start = ordered(ends)[0]
    elif not ends and counter:
        start = ordered(counter)[0]
    else:
        return None
    path = [start]
    used = set()
    current = path[0]
    while True:
        following = None
        for edge in ordered(current.link_edges):
            if edge in group and edge not in used:
                following = edge
                break
        if following is None:
            break
        used.add(following)
        current = following.other_vert(current)
        path.append(current)
    return path if len(used) == len(group) else None


def on_rim(vertex):
    return any(len(edge.link_faces) == 1 for edge in vertex.link_edges)


def grid_rows(faces):
    rows = []
    for group in edge_chains(across_edges(faces)):
        path = chain_path(group)
        if path is None:
            continue
        if path[0] is path[-1]:
            rows.append(path)
            continue
        if not on_rim(path[0]) or not on_rim(path[-1]):
            continue
        rows.append(path)
    return rows


def row_links(rows, faces):
    holder = {}
    for index, path in enumerate(rows):
        for vertex in path:
            holder.setdefault(vertex, set()).add(index)
    weights = {}
    for face in ordered(faces):
        marks = set()
        for vertex in face.verts:
            marks |= holder.get(vertex, set())
        for first in marks:
            for second in marks:
                if first != second:
                    key = (first, second)
                    weights[key] = weights.get(key, 0) + 1
    links = {}
    for (first, second), weight in weights.items():
        links.setdefault(first, {})[second] = weight
    return links


def row_component(seed, links, seen):
    stack = [seed]
    group = {seed}
    seen.add(seed)
    while stack:
        current = stack.pop()
        for other in sorted(links.get(current, {})):
            if other not in group:
                group.add(other)
                seen.add(other)
                stack.append(other)
    return group


def row_distances(seed, group, links):
    distance = {seed: 0}
    queue = [seed]
    while queue:
        current = queue.pop(0)
        for other in sorted(links.get(current, {})):
            if other in group and other not in distance:
                distance[other] = distance[current] + 1
                queue.append(other)
    return distance


def row_chain(group, links):
    first = row_distances(min(group), group, links)
    start = max(sorted(first), key=lambda item: first[item])
    second = row_distances(start, group, links)
    finish = max(sorted(second), key=lambda item: second[item])
    chain = [finish]
    while chain[-1] != start:
        current = chain[-1]
        options = [other for other in sorted(links.get(current, {}))
                   if other in second and second[other] == second[current] - 1]
        if not options:
            break
        chain.append(options[0])
    placed = set(chain)
    pending = sorted(item for item in group if item not in placed)
    while pending:
        best = None
        for item in pending:
            for other in sorted(links.get(item, {})):
                if other in placed:
                    position = chain.index(other)
                    if best is None or (second.get(item, 0), item) < best[0]:
                        best = ((second.get(item, 0), item), item, position)
        if best is None:
            chain.extend(pending)
            break
        _, item, position = best
        chain.insert(position + 1, item)
        placed.add(item)
        pending.remove(item)
    return chain


def join_chains(pieces, centres):
    pieces = sorted(pieces, key=lambda chain: (-len(chain), chain[0]))
    order = list(pieces[0])
    pending = list(pieces[1:])
    while pending:
        best = None
        for position, chain in enumerate(pending):
            for flipped in (False, True):
                candidate = list(reversed(chain)) if flipped else list(chain)
                head = (centres[order[0]] - centres[candidate[-1]]).length
                tail = (centres[order[-1]] - centres[candidate[0]]).length
                if best is None or head < best[0]:
                    best = (head, position, candidate, True)
                if tail < best[0]:
                    best = (tail, position, candidate, False)
        _, position, candidate, prepend = best
        pending.pop(position)
        order = candidate + order if prepend else order + candidate
    return order


def order_rows(rows, faces):
    links = row_links(rows, faces)
    centres = [sum((vertex.co for vertex in path), Vector()) / len(path)
               for path in rows]
    seen = set()
    pieces = []
    for index in range(len(rows)):
        if index in seen:
            continue
        pieces.append(row_chain(row_component(index, links, seen), links))
    order = join_chains(pieces, centres)
    if len(order) != len(rows):
        return None
    return [rows[index] for index in order]


def orient_rows(rows):
    aligned = [list(rows[0])]
    for path in rows[1:]:
        head = aligned[-1][0]
        tail = aligned[-1][-1]
        straight = ((path[0].co - head.co).length + (path[-1].co - tail.co).length)
        crossed = ((path[-1].co - head.co).length + (path[0].co - tail.co).length)
        aligned.append(list(reversed(path)) if crossed < straight else list(path))
    return aligned


def cycle_run(cycle, place, start, finish):
    count = len(cycle)
    span = (place[finish] - place[start]) % count
    return [cycle[(place[start] + step) % count] for step in range(span + 1)]


def arc_between(cycle, place, start, finish, blocked):
    if start not in place or finish not in place:
        return None
    forward = cycle_run(cycle, place, start, finish)
    backward = cycle_run(cycle, place, finish, start)
    backward.reverse()
    options = [run for run in (forward, backward)
               if not any(vertex in blocked for vertex in run[1:-1])]
    if not options:
        return None
    return min(options, key=len)


def row_centre(row):
    return (row[0].co + row[-1].co) * 0.5


def split_cap(arc, row, tangent):
    inner = [vertex for vertex in arc[1:-1] if vertex not in set(row)]
    axis = row[-1].co - row[0].co
    if not inner or axis.length <= 1.0e-12 or tangent is None:
        return [], [], inner
    axis = axis.normalized()
    centre = row_centre(row)
    flat = []
    for vertex in inner:
        offset = vertex.co - centre
        flat.append(abs(offset.dot(axis)) > abs(offset.dot(tangent)))
    low = 0
    while low < len(inner) and flat[low]:
        low += 1
    high = len(inner) - 1
    while high >= low and flat[high]:
        high -= 1
    return inner[:low], inner[high + 1:], inner[low:high + 1]


def fold_arc(inner, outward):
    sections = []
    low, high = 0, len(inner) - 1
    while low < high:
        sections.append([inner[low], inner[high]])
        low += 1
        high -= 1
    if low != high:
        return sections
    apex = inner[low]
    if sections and outward is not None:
        last = sections[-1]
        offset = apex.co - (last[0].co + last[-1].co) * 0.5
        if offset.dot(outward) <= 0.0:
            last.insert(1, apex)
            return sections
    sections.append([apex, apex])
    return sections


def open_ribbon(component, rows, matrix):
    cycle = boundary_cycle(component)
    if cycle is None:
        return None
    place = {vertex: index for index, vertex in enumerate(cycle)}
    marks = set()
    for path in rows:
        marks.update(path)
    head, tail = set(rows[0]), set(rows[-1])
    lead = arc_between(cycle, place, rows[0][0], rows[0][-1], marks - head)
    trail = arc_between(cycle, place, rows[-1][0], rows[-1][-1], marks - tail)
    if lead is None or trail is None:
        return None
    ladder = [list(path) for path in rows]
    forward = row_centre(rows[1]) - row_centre(rows[0])
    backward = row_centre(rows[-1]) - row_centre(rows[-2])
    forward = forward.normalized() if forward.length > 1.0e-12 else None
    backward = backward.normalized() if backward.length > 1.0e-12 else None
    left, right, middle = split_cap(lead, rows[0], forward)
    ladder[0] = list(reversed(left)) + ladder[0] + list(reversed(right))
    opening = list(reversed(fold_arc(middle, -forward if forward else None)))
    left, right, middle = split_cap(trail, rows[-1], backward)
    ladder[-1] = list(reversed(left)) + ladder[-1] + list(reversed(right))
    closing = fold_arc(middle, backward)
    sections = opening + ladder + closing
    ladder = [[matrix @ vertex.co for vertex in path] for path in sections]
    return [path[0] for path in ladder], [path[-1] for path in ladder], ladder


def tube_major_pair(seed, correspondences, matrix):
    """Choose one pair of real longitudinal rails, independent of the tip used as seed."""
    ordered_rows = [seed]
    for mapping in correspondences:
        ordered_rows.append([mapping[v] for v in ordered_rows[-1]])
    # Remove translation before projection to preserve small sections far from the origin.
    linear = matrix.to_3x3()
    origin = seed[0].co
    rings = [[linear @ (v.co - origin) for v in row] for row in ordered_rows]
    count = len(seed)
    centres = [sum(row, Vector()) / count for row in rings]
    tangents = [(centres[min(i + 1, len(rings) - 1)] - centres[max(i - 1, 0)]).normalized()
                for i in range(len(rings))]
    # Transport each transverse direction across bends before scoring twist.
    rotations = [a.rotation_difference(b) if a.length_squared and b.length_squared else None
                 for a, b in zip(tangents, tangents[1:])]
    best = None
    for i in range(count):
        for j in range(i + 1, count):
            # An adjacent pair leaves a two-point profile on one side.
            if count >= 4 and j - i in (1, count - 1):
                continue
            vectors = []
            for ring, tangent in zip(rings, tangents):
                chord = ring[j] - ring[i]
                vectors.append(chord - tangent * chord.dot(tangent))
            spans = [v.length for v in vectors]
            penalties = []
            for a, b, rotation in zip(vectors, vectors[1:], rotations):
                if rotation is None or not a.length_squared or not b.length_squared:
                    continue
                cosine = (rotation @ a.normalized()).dot(b.normalized())
                penalties.append(min(a.length, b.length) * max(0.0, 1.0 - cosine))
            # Summed spans give the same ranking as their mean. Narrow tips carry
            # little weight. A consistent rail beats a similarly wide twisting one.
            score = math.fsum(spans) - 0.5 * math.fsum(penalties)
            identity = min(tuple(sorted((row[i].index, row[j].index))) for row in ordered_rows)
            rank = (score, -identity[0], -identity[1])
            if best is None or rank > best[0]:
                best = (rank, i, j)
    return best[1], best[2]


def ring_correspondence(row, next_row):
    targets = set(next_row)
    mapping = {}
    for vertex in row:
        matches = [other for other in
                  (edge.other_vert(vertex) for edge in vertex.link_edges)
                  if other in targets]
        if len(matches) != 1:
            return None
        mapping[vertex] = matches[0]
    if len(set(mapping.values())) != len(mapping):
        return None
    return mapping


def ring_marks(rings):
    marks = set()
    for ring in rings:
        marks.update(ring)
    return marks


def cap_layers(marks, end_ring):
    seen = set(marks)
    frontier = []
    for vertex in ordered(end_ring):
        for edge in ordered(vertex.link_edges):
            other = edge.other_vert(vertex)
            if other not in seen:
                seen.add(other)
                frontier.append(other)
    layers = []
    while frontier:
        layers.append(ordered(frontier))
        following = []
        for vertex in frontier:
            for edge in ordered(vertex.link_edges):
                other = edge.other_vert(vertex)
                if other not in seen:
                    seen.add(other)
                    following.append(other)
        frontier = following
    return layers


def layer_order(layer):
    members = set(layer)
    links = {}
    for vertex in layer:
        links[vertex] = [edge.other_vert(vertex)
                         for edge in ordered(vertex.link_edges)
                         if edge.other_vert(vertex) in members]
    order = [min(layer, key=lambda vertex: (len(links[vertex]), vertex.index))]
    seen = set(order)
    while True:
        following = None
        for other in links[order[-1]]:
            if other not in seen:
                following = other
                break
        if following is None:
            break
        order.append(following)
        seen.add(following)
    return order if len(order) == len(layer) else ordered(layer)


def nearest_vertex(layer, point):
    return min(layer, key=lambda vertex: ((vertex.co - point).length_squared,
                                          vertex.index))


def layer_arc(layer, front_point, back_point):
    if len(layer) < 2:
        return [layer[0], layer[0]]
    order = layer_order(layer)
    place = {vertex: index for index, vertex in enumerate(order)}
    front = nearest_vertex(order, front_point)
    back = nearest_vertex(order, back_point)
    if front is back:
        return [front, front]
    return cycle_run(order, place, front, back)


def cap_arcs(layers, anchor):
    arcs = []
    front = anchor[0].co.copy()
    back = anchor[-1].co.copy()
    for layer in layers:
        arc = layer_arc(layer, front, back)
        arcs.append(arc)
        front = arc[0].co.copy()
        back = arc[-1].co.copy()
    return arcs


def closed_ribbons(rows, matrix):
    rings = [row[:-1] for row in rows]
    if len(rings[0]) < 3:
        return []
    correspondences = []
    for index in range(len(rings) - 1):
        mapping = ring_correspondence(rings[index], rings[index + 1])
        if mapping is None or len(mapping) != len(rings[index]):
            return []
        correspondences.append(mapping)
    seed = rings[0]
    left_index, right_index = tube_major_pair(seed, correspondences, matrix)
    place = {vertex: index for index, vertex in enumerate(seed)}
    starts = [cycle_run(seed, place, seed[left_index], seed[right_index]),
             cycle_run(seed, place, seed[right_index], seed[left_index])]
    marks = ring_marks(rings)
    head_layers = cap_layers(marks, rings[0])
    tail_layers = cap_layers(marks, rings[-1])
    ribbons = []
    for start in starts:
        arc_rows = [start]
        for mapping in correspondences:
            arc_rows.append([mapping[vertex] for vertex in arc_rows[-1]])
        opening = list(reversed(cap_arcs(head_layers, arc_rows[0])))
        closing = cap_arcs(tail_layers, arc_rows[-1])
        arc_rows = opening + arc_rows + closing
        # A closed body can meet an open root. Its rail endpoints remain valid,
        # but the missing return arc must not be sampled as a straight chord.
        ladder = []
        for arc in arc_rows:
            connected = all(a is b or any(e.other_vert(a) is b for e in a.link_edges)
                            for a, b in zip(arc, arc[1:]))
            ladder.append([matrix @ vertex.co for vertex in arc] if connected else [])
        ribbons.append(([matrix @ arc[0].co for arc in arc_rows],
                        [matrix @ arc[-1].co for arc in arc_rows], ladder))
    if any(not a and not b for a, b in zip(ribbons[0][2], ribbons[1][2])):
        return []
    return ribbons


def tube_body_rows(rows, faces, component):
    """Identify an uninterrupted tube axis when a tapered end changes ring size."""
    by_size = {}
    for row in rows:
        if row[0] is row[-1] and len(row) >= 5:
            by_size.setdefault(len(row), []).append(row)
    if not by_size:
        return None
    body = max(by_size.values(), key=len)
    if len(body) < 3 or len(body) * 2 <= len(rows):
        return None
    body = order_rows(body, faces)
    if not body or any(ring_correspondence(a[:-1], b[:-1]) is None
                       for a, b in zip(body, body[1:])):
        return None
    marks = ring_marks(body)
    if len(marks) != len(body) * (len(body[0]) - 1):
        return None
    covered = set(marks)
    for end in (body[0], body[-1]):
        layers = cap_layers(marks, end[:-1])
        if len(layers) >= len(body):
            return None
        for layer in layers:
            if len(layer) >= len(end) or covered.intersection(layer):
                return None
            # A cap is a single connected chain or ring of source edges. Never
            # cross to another lock or invent a link between disconnected tips.
            vertices = set(layer)
            links = {v: {e.other_vert(v) for e in v.link_edges} & vertices for v in layer}
            if any(len(adjacent) > 2 for adjacent in links.values()):
                return None
            reached = set()
            stack = [layer[0]]
            while stack:
                v = stack.pop()
                if v not in reached:
                    reached.add(v)
                    stack.extend(links[v] - reached)
            if reached != vertices:
                return None
            covered.update(vertices)
    return body if covered == set(component) else None


def extract_ribbons(component, matrix):
    faces = set()
    for vertex in component:
        faces.update(vertex.link_faces)
    rows = grid_rows(faces)
    if len(rows) < 2:
        return []
    if any(row[0] is row[-1] for row in rows) and (
            any(row[0] is not row[-1] for row in rows) or len({len(r) for r in rows}) > 1):
        body = tube_body_rows(rows, faces, component)
        if body:
            return closed_ribbons(body, matrix)
    rows = order_rows(rows, faces)
    if rows is None:
        return []
    rows = orient_rows(rows)
    if all(row[0] is row[-1] for row in rows):
        return closed_ribbons(rows, matrix)
    ribbon = open_ribbon(component, rows, matrix)
    return [ribbon] if ribbon is not None else []


def strand_frames(cross_sections):
    centers = [(left + right) * 0.5 for _, left, right in cross_sections]
    widths = [(right - left).length for _, left, right in cross_sections]
    count = len(centers)
    tangents = []
    for index in range(count):
        if index == 0:
            tangent = centers[1] - centers[0]
        elif index == count - 1:
            tangent = centers[-1] - centers[-2]
        else:
            tangent = centers[index + 1] - centers[index - 1]
        if tangent.length <= 1.0e-12:
            tangent = Vector((0.0, 0.0, 1.0))
        tangents.append(tangent.normalized())
    raw = []
    for index in range(count):
        _, left, right = cross_sections[index]
        axis = right - left
        if axis.length <= PAIR_WELD_DISTANCE:
            raw.append(None)
            continue
        tangent = tangents[index]
        axis = axis - tangent * axis.dot(tangent)
        raw.append(None if axis.length <= 1.0e-12 else axis.normalized())
    valid = [index for index in range(count) if raw[index] is not None]
    if not valid:
        raw = [tangents[index].orthogonal().normalized() for index in range(count)]
        valid = list(range(count))
    directions = []
    for index in range(count):
        source = raw[index]
        if source is None:
            source = raw[min(valid, key=lambda candidate: abs(candidate - index))]
        tangent = tangents[index]
        axis = source - tangent * source.dot(tangent)
        if axis.length <= 1.0e-12:
            axis = tangent.orthogonal()
        directions.append(axis.normalized())
    return centers, widths, tangents, directions


class Strand:
    def __init__(self, left, right, ladder, shell_faces, shell_indices, vertex_count):
        self.left = left
        self.right = right
        self.ladders = [ladder]
        self.shells = [shell_faces]
        self.shell_indices = shell_indices
        self.vertex_count = vertex_count
        self.rebuild()
        if self.centers[0].z < self.centers[-1].z:
            self.left.reverse()
            self.right.reverse()
            self.ladders[0].reverse()
            self.rebuild()

    def rebuild(self):
        self.cross_sections = [(float(index), self.left[index], self.right[index])
                               for index in range(len(self.left))]
        centers, widths, tangents, directions = strand_frames(self.cross_sections)
        self.centers = centers
        self.widths = widths
        self.tangents = tangents
        self.directions = directions

    @property
    def mean_width(self):
        return sum(self.widths) / len(self.widths)

    @property
    def faces(self):
        merged = []
        for shell in self.shells:
            merged.extend(shell)
        return merged


def edge_connected_groups(faces, blocked=None):
    blocked = blocked or set()
    remaining = set(faces)
    groups = []
    while remaining:
        seed = ordered(remaining)[0]
        remaining.discard(seed)
        stack = [seed]
        group = {seed}
        while stack:
            face = stack.pop()
            for edge in face.edges:
                if edge in blocked:
                    continue
                for neighbour in edge.link_faces:
                    if neighbour in remaining:
                        remaining.discard(neighbour)
                        group.add(neighbour)
                        stack.append(neighbour)
        groups.append(group)
    return groups


def submesh_from_faces(faces):
    mesh = bmesh.new()
    lookup = {}
    for face in ordered(faces):
        for vertex in face.verts:
            if vertex not in lookup:
                lookup[vertex] = mesh.verts.new(vertex.co)
    mesh.verts.ensure_lookup_table()
    for face in ordered(faces):
        try:
            mesh.faces.new([lookup[vertex] for vertex in face.verts])
        except ValueError:
            continue
    mesh.faces.ensure_lookup_table()
    mesh.edges.ensure_lookup_table()
    mesh.verts.index_update()
    mesh.edges.index_update()
    mesh.faces.index_update()
    return mesh


def rail_coincidence(first, second):
    points_a = first.left + first.right
    points_b = second.left + second.right
    hits_a = sum(1 for point in points_a
                 if any((point - other).length < PAIR_WELD_DISTANCE for other in points_b))
    hits_b = sum(1 for point in points_b
                 if any((point - other).length < PAIR_WELD_DISTANCE for other in points_a))
    return max(hits_a / float(len(points_a)), hits_b / float(len(points_b)))


def island_face_loops(island, matrix):
    faces = set()
    for vertex in island:
        faces.update(vertex.link_faces)
    return [[matrix @ vertex.co for vertex in face.verts] for face in ordered(faces)]


def ribbon_entries(ribbons, loops, size, covered):
    entries = []
    for index, ribbon in enumerate(ribbons):
        if index == 0:
            entries.append((ribbon, loops, size, covered))
        else:
            entries.append((ribbon, [], 0, set()))
    return entries


def ribbon_from_faces(faces, matrix):
    sub = submesh_from_faces(faces)
    islands = shell_islands(sub)
    if len(islands) != 1:
        sub.free()
        return []
    ribbons = extract_ribbons(islands[0], matrix)
    if not ribbons:
        sub.free()
        return []
    loops = island_face_loops(islands[0], matrix)
    size = len(islands[0])
    sub.free()
    return ribbon_entries(ribbons, loops, size, set(faces))


TIP_ANGLE_LIMIT = 70.0


def corner_angle(face, vertex):
    verts = list(face.verts)
    index = verts.index(vertex)
    before = verts[index - 1].co - vertex.co
    after = verts[(index + 1) % len(verts)].co - vertex.co
    if before.length < 1.0e-12 or after.length < 1.0e-12:
        return 0.0
    return math.acos(max(-1.0, min(1.0, before.normalized().dot(after.normalized()))))


def angle_sum(vertex):
    return math.degrees(sum(corner_angle(face, vertex) for face in vertex.link_faces))


TIP_SHARP_ANGLE = 80.0
TIP_CROTCH_ANGLE = 270.0


def boundary_path_peak(angles, count, first, second):
    forward = [(first + step) % count for step in range((second - first) % count + 1)]
    backward = [(second + step) % count for step in range((first - second) % count + 1)]
    path = forward if len(forward) <= len(backward) else backward
    inner = [angles[index] for index in path[1:-1]]
    return max(inner) if inner else 0.0


def tip_clusters(island):
    cycle = boundary_cycle(island)
    if cycle is None:
        return None
    angles = [angle_sum(vertex) for vertex in cycle]
    marks = [index for index in range(len(cycle)) if angles[index] < TIP_SHARP_ANGLE]
    if not marks:
        return []
    count = len(cycle)
    parent = {index: index for index in marks}

    def root(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for first in range(len(marks)):
        for second in range(first + 1, len(marks)):
            if boundary_path_peak(angles, count, marks[first], marks[second]) < TIP_CROTCH_ANGLE:
                low, high = root(marks[first]), root(marks[second])
                if low != high:
                    parent[low] = high
    groups = {}
    for index in marks:
        groups.setdefault(root(index), []).append(index)
    representatives = []
    for members in groups.values():
        best = min(members, key=lambda index: angles[index])
        representatives.append(cycle[best])
    return representatives


def tip_vertices(island, limit=TIP_ANGLE_LIMIT):
    result = []
    for vertex in ordered(island):
        if not any(len(edge.link_faces) == 1 for edge in vertex.link_edges):
            continue
        if angle_sum(vertex) < limit:
            result.append(vertex)
    return result


CROTCH_ANGLE_SUM = 270.0
CROTCH_RIM_ANGLE = 45.0


class FacePatch(object):
    def __init__(self, faces):
        self.faces = set(faces)
        self.verts = set()
        self.edges = set()
        for face in self.faces:
            self.verts.update(face.verts)
            self.edges.update(face.edges)
        self.degree = {}
        for edge in self.edges:
            self.degree[edge] = sum(1 for face in edge.link_faces
                                    if face in self.faces)
        self.rim = set(edge for edge in self.edges if self.degree[edge] < 2)

    def interior_edges(self, vertex):
        return [edge for edge in ordered(vertex.link_edges)
                if edge in self.edges and self.degree[edge] == 2]

    def rim_edges(self, vertex):
        return [edge for edge in ordered(vertex.link_edges) if edge in self.rim]

    def linked_faces(self, edge):
        return [face for face in edge.link_faces if face in self.faces]

    def angle_sum(self, vertex):
        return math.degrees(sum(corner_angle(face, vertex)
                                for face in vertex.link_faces
                                if face in self.faces))

    def rim_angle(self, vertex):
        rim = self.rim_edges(vertex)
        if len(rim) != 2:
            return None
        first = rim[0].other_vert(vertex).co - vertex.co
        second = rim[1].other_vert(vertex).co - vertex.co
        if first.length < 1.0e-12 or second.length < 1.0e-12:
            return None
        return math.degrees(first.angle(second))

    def loop_step(self, edge, vertex):
        interior = self.interior_edges(vertex)
        if len(interior) + len(self.rim_edges(vertex)) != 4 or not interior:
            return None
        faces = set(self.linked_faces(edge))
        for other in interior:
            if other is edge:
                continue
            if not (set(self.linked_faces(other)) & faces):
                return other
        return None


def edge_direction(edge, vertex):
    span = edge.other_vert(vertex).co - vertex.co
    if span.length < 1.0e-12:
        return None
    return span.normalized()


def crotch_vertices(patch):
    result = []
    for vertex in ordered(patch.verts):
        if len(patch.rim_edges(vertex)) != 2:
            continue
        if patch.angle_sum(vertex) < CROTCH_ANGLE_SUM:
            continue
        angle = patch.rim_angle(vertex)
        if angle is None or angle > CROTCH_RIM_ANGLE:
            continue
        result.append(vertex)
    return result


def inward_direction(patch, vertex):
    rim = patch.rim_edges(vertex)
    first = edge_direction(rim[0], vertex)
    second = edge_direction(rim[1], vertex)
    if first is None or second is None:
        return None
    span = first + second
    if span.length < 1.0e-9:
        return None
    return -span.normalized()


def crotch_start_edge(patch, crotch):
    inward = inward_direction(patch, crotch)
    if inward is None:
        return None
    best = None
    for edge in patch.interior_edges(crotch):
        span = edge_direction(edge, crotch)
        if span is None:
            continue
        score = span.dot(inward)
        if best is None or score > best[0]:
            best = (score, edge)
    if best is None or best[0] <= 0.0:
        return None
    return best[1]


def walk_loop_cut(patch, crotch, start):
    chain = [start]
    visited = {start}
    node = start.other_vert(crotch)
    current = start
    while not patch.rim_edges(node):
        following = patch.loop_step(current, node)
        if following is None or following in visited:
            incoming = edge_direction(current, node)
            if incoming is None:
                return None
            best = None
            for other in patch.interior_edges(node):
                if other is current or other in visited:
                    continue
                span = edge_direction(other, node)
                if span is None:
                    continue
                score = -span.dot(incoming)
                if best is None or score > best[0]:
                    best = (score, other)
            if best is None or best[0] <= 0.0:
                return None
            following = best[1]
        visited.add(following)
        chain.append(following)
        node = following.other_vert(node)
        current = following
    return chain


def group_tip_count(group, tips):
    return sum(1 for tip in tips
               if any(face in group for face in tip.link_faces))


def crotch_has_partner(crotch, partners):
    return any((crotch.co - point).length < PAIR_WELD_DISTANCE for point in partners)


def split_patch_by_loops(patch, tips, partners):
    local = [tip for tip in tips
             if any(face in patch.faces for face in tip.link_faces)]
    blocked = set()
    count = len(edge_connected_groups(patch.faces))
    for crotch in crotch_vertices(patch):
        start = crotch_start_edge(patch, crotch)
        if start is None:
            continue
        chain = walk_loop_cut(patch, crotch, start)
        if not chain:
            continue
        merged = blocked | set(chain)
        groups = edge_connected_groups(patch.faces, merged)
        if len(groups) <= count:
            continue
        if local:
            tally = [group_tip_count(group, local) for group in groups]
            if min(tally) < 1 and not crotch_has_partner(crotch, partners):
                continue
        blocked = merged
        count = len(groups)
    return edge_connected_groups(patch.faces, blocked)


def mesh_patches(islands):
    entries = []
    for shell_index, island in enumerate(islands):
        faces = set()
        for vertex in island:
            faces.update(vertex.link_faces)
        clustered = tip_clusters(island)
        tips = clustered if clustered is not None else tip_vertices(island, TIP_ANGLE_LIMIT)
        for group in edge_connected_groups(faces):
            entries.append((shell_index, tips, FacePatch(group)))
    return entries


def split_all_patches(islands, matrix):
    patches = mesh_patches(islands)
    marks = [[vertex.co.copy() for vertex in crotch_vertices(patch)]
             for _, _, patch in patches]
    produced = {}
    for position, entry in enumerate(patches):
        shell_index, tips, patch = entry
        partners = []
        for other in range(len(marks)):
            if other != position:
                partners.extend(marks[other])
        for piece in split_patch_by_loops(patch, tips, partners):
            for ribbon in ribbon_from_faces(piece, matrix):
                produced.setdefault(shell_index, []).append(ribbon)
    return produced


def collect_strands(source_object, split_branches=True):
    mesh = bmesh.new()
    mesh.from_mesh(source_object.data)
    mesh.verts.ensure_lookup_table()
    matrix = source_object.matrix_world
    rejected = []
    leftover = []
    entries = []
    islands = shell_islands(mesh)
    produced = split_all_patches(islands, matrix) if split_branches else {}
    for shell_index, island in enumerate(islands):
        loops = island_face_loops(island, matrix)
        if split_branches:
            found = produced.get(shell_index, [])
        else:
            found = ribbon_entries(extract_ribbons(island, matrix), loops,
                                   len(island), set())
        if not found:
            rejected.append((shell_index, len(island), "无法提取为发片条带"))
            leftover.append(loops)
            continue
        covered = set()
        for entry in found:
            covered |= entry[3]
            entries.append((shell_index, entry))
        island_faces = set()
        for vertex in island:
            island_faces.update(vertex.link_faces)
        missing = island_faces - covered
        if missing and covered:
            leftover.append([[matrix @ vertex.co for vertex in face.verts]
                             for face in ordered(missing)])
    candidates = []
    for shell_index, entry in entries:
        left, right, ladder = entry[0]
        candidates.append(Strand(left, right, ladder, entry[1], [shell_index], entry[2]))
    strands = []
    for candidate in sorted(candidates, key=lambda item: -len(item.centers)):
        merged = False
        for strand in strands:
            if rail_coincidence(strand, candidate) >= PAIR_COINCIDENCE_FRACTION:
                strand.ladders.extend(candidate.ladders)
                strand.shells.extend(candidate.shells)
                strand.shell_indices.extend(candidate.shell_indices)
                strand.vertex_count += candidate.vertex_count
                merged = True
                break
        if not merged:
            strands.append(candidate)
    mesh.free()
    return strands, rejected, leftover


def project_section(points, origin, axis_x, axis_y, width):
    planar = []
    for point in points:
        offset = point - origin
        planar.append((offset.dot(axis_x) / width, offset.dot(axis_y) / width))
    return planar


def matching_section(ladder, first, second):
    for path in ladder:
        if len(path) < 2:
            continue
        head = (path[0] - first).length
        tail = (path[-1] - second).length
        if head < PAIR_WELD_DISTANCE and tail < PAIR_WELD_DISTANCE:
            return path
        if (path[-1] - first).length < PAIR_WELD_DISTANCE and                 (path[0] - second).length < PAIR_WELD_DISTANCE:
            return list(reversed(path))
    return None


def polyline_steps(points):
    steps = [0.0]
    for index in range(1, len(points)):
        steps.append(steps[-1] + math.hypot(points[index][0] - points[index - 1][0],
                                            points[index][1] - points[index - 1][1]))
    return steps


def polyline_turn(points, index):
    before = (points[index][0] - points[index - 1][0],
              points[index][1] - points[index - 1][1])
    after = (points[index + 1][0] - points[index][0],
             points[index + 1][1] - points[index][1])
    first = math.hypot(before[0], before[1])
    second = math.hypot(after[0], after[1])
    if first <= 1.0e-12 or second <= 1.0e-12:
        return 0.0
    cosine = (before[0] * after[0] + before[1] * after[1]) / (first * second)
    return math.acos(max(-1.0, min(1.0, cosine)))


def corner_indices(points, corner_angle):
    marks = [0]
    for index in range(1, len(points) - 1):
        if polyline_turn(points, index) >= corner_angle:
            marks.append(index)
    marks.append(len(points) - 1)
    return marks


def share_extras(spans, extras):
    total = sum(spans)
    if total <= 1.0e-12:
        shares = [0] * len(spans)
        for step in range(extras):
            shares[step % len(spans)] += 1
        return shares
    exact = [span * extras / total for span in spans]
    shares = [int(value) for value in exact]
    order = sorted(range(len(spans)), key=lambda index: (-(exact[index] - shares[index]), index))
    for step in range(extras - sum(shares)):
        shares[order[step % len(order)]] += 1
    return shares


def sample_between(points, steps, low, high, count):
    span = steps[high] - steps[low]
    samples = []
    for step in range(1, count + 1):
        target = steps[low] + span * step / float(count + 1)
        position = low + 1
        while position < high and steps[position] < target:
            position += 1
        width = steps[position] - steps[position - 1]
        blend = 0.0 if width <= 1.0e-12 else (target - steps[position - 1]) / width
        blend = max(0.0, min(1.0, blend))
        first, second = points[position - 1], points[position]
        samples.append((first[0] + (second[0] - first[0]) * blend,
                        first[1] + (second[1] - first[1]) * blend))
    return samples


def resample_profile(points, count, corner_angle):
    if count < 2 or len(points) < 2:
        return [points[0]] * count
    marks = corner_indices(points, corner_angle)
    if count <= len(marks):
        return [points[marks[int(round(step * (len(marks) - 1) / float(count - 1)))]]
                for step in range(count)]
    steps = polyline_steps(points)
    spans = [steps[marks[index + 1]] - steps[marks[index]]
             for index in range(len(marks) - 1)]
    shares = share_extras(spans, count - len(marks))
    samples = []
    for index in range(len(marks) - 1):
        samples.append(points[marks[index]])
        samples.extend(sample_between(points, steps, marks[index], marks[index + 1],
                                      shares[index]))
    samples.append(points[marks[-1]])
    return samples


def strand_profile(strand, frames, corner_angle):
    gathered = {}
    # A tapered tube can have an open cap. Keep its original endpoints for
    # the path fit, but only average sections measured on both sides of it.
    paired_cap = (len(strand.ladders) == 2 and
                  any(not arc for ladder in strand.ladders for arc in ladder))
    for index in range(len(strand.widths)):
        width = strand.widths[index]
        if width <= 1.0e-9:
            continue
        axis_x, axis_y = frames[index]
        origin = strand.centers[index]
        sections = [matching_section(ladder, strand.left[index], strand.right[index])
                    for ladder in strand.ladders]
        if paired_cap and any(not path or len(path) < 3 for path in sections):
            continue
        for order, path in enumerate(sections):
            if path is None or len(path) < 2:
                continue
            gathered.setdefault(order, []).append(
                (width, project_section(path, origin, axis_x, axis_y, width)))
    if not gathered:
        return None
    polylines = []
    for order in sorted(gathered):
        entries = gathered[order]
        count = max(len(planar) for _, planar in entries)
        total = sum(width for width, _ in entries)
        blended = [[0.0, 0.0] for _ in range(count)]
        for width, planar in entries:
            for position, sample in enumerate(
                    resample_profile(planar, count, corner_angle)):
                blended[position][0] += sample[0] * width
                blended[position][1] += sample[1] * width
        polylines.append([(entry[0] / total, entry[1] / total) for entry in blended])
    return polylines


def rail_chord_error(strand, parameters, low, high, index):
    span = parameters[high] - parameters[low]
    factor = 0.0 if span <= 1.0e-15 else (parameters[index] - parameters[low]) / span
    worst = 0.0
    for rail in (strand.left, strand.right):
        worst = max(worst, (rail[index] - rail[low].lerp(rail[high], factor)).length)
    return worst


def decimate_indices(strand, tolerance):
    parameters = centerline_parameters(strand.centers)

    def walk(low, high):
        if high - low < 2:
            return []
        worst_index = low
        worst_distance = -1.0
        for index in range(low + 1, high):
            distance = rail_chord_error(strand, parameters, low, high, index)
            if distance > worst_distance:
                worst_index = index
                worst_distance = distance
        if worst_distance <= tolerance:
            return []
        return walk(low, worst_index) + [worst_index] + walk(worst_index, high)

    return [0] + walk(0, len(strand.centers) - 1) + [len(strand.centers) - 1]


PROFILE_SAMPLES = 9


def profile_envelope(polylines):
    lower = []
    upper = []
    for step in range(PROFILE_SAMPLES):
        target = -0.5 + step / float(PROFILE_SAMPLES - 1)
        hits = []
        for polyline in polylines:
            for index in range(len(polyline)):
                first = polyline[index]
                second = polyline[(index + 1) % len(polyline)]
                if abs(second[0] - first[0]) < 1.0e-12:
                    if abs(first[0] - target) < 1.0e-9:
                        hits.extend([first[1], second[1]])
                    continue
                low, high = min(first[0], second[0]), max(first[0], second[0])
                if target < low - 1.0e-9 or target > high + 1.0e-9:
                    continue
                blend = (target - first[0]) / (second[0] - first[0])
                hits.append(first[1] + (second[1] - first[1]) * blend)
        if not hits:
            hits = [0.0]
        lower.append(min(hits))
        upper.append(max(hits))
    return lower + upper


def profile_difference(first, second):
    gap = max(abs(first[index] - second[index]) for index in range(len(first)))
    reach = max(max(first) - min(first), max(second) - min(second), 1.0e-9)
    return gap / reach


def solid_outline(polylines):
    usable = [line for line in polylines if len(line) >= 2]
    if not usable:
        return None
    ranked = sorted(usable, key=lambda line: sum(point[1] for point in line) / len(line))
    front = list(ranked[0])
    if len(ranked) > 1:
        back = list(ranked[-1])
    else:
        # The fitted profile can be tilted or offset. Reflect about its actual
        # chord so both open splines share the exact same seam endpoints.
        x0, y0 = front[0]
        dx, dy = front[-1][0] - x0, front[-1][1] - y0
        length_sq = dx * dx + dy * dy
        if length_sq <= 1.0e-24:
            return None
        back = [front[0]]
        for x, y in front[1:-1]:
            twice_distance = 2.0 * ((y - y0) * dx - (x - x0) * dy) / length_sq
            back.append((x + dy * twice_distance, y - dx * twice_distance))
        back.append(front[-1])
    return [front, list(reversed(back))]


def create_profile_object(name, polylines):
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = '2D'
    for polyline in polylines:
        spline = curve.splines.new('POLY')
        spline.points.add(len(polyline) - 1)
        for index, point in enumerate(polyline):
            spline.points[index].co = (point[0], point[1], 0.0, 1.0)
        spline.use_cyclic_u = False
    return bpy.data.objects.new(name, curve)


def create_probe_object(name):
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = '2D'
    spline = curve.splines.new('POLY')
    spline.points.add(2)
    for index, point in enumerate(((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))):
        spline.points[index].co = (point[0], point[1], 0.0, 1.0)
    spline.use_cyclic_u = False
    return bpy.data.objects.new(name, curve)


def set_path_spline(curve, centers, widths, resolution):
    curve.splines.clear()
    spline = curve.splines.new('NURBS')
    spline.points.add(len(centers) - 1)
    for index, center in enumerate(centers):
        point = spline.points[index]
        point.co = (center.x, center.y, center.z, 1.0)
        point.radius = widths[index]
        point.tilt = 0.0
    spline.order_u = min(PATH_ORDER, len(centers))
    spline.use_endpoint_u = True
    spline.use_cyclic_u = False
    spline.resolution_u = resolution
    spline.use_smooth = True


def create_path_curve(name, profile_object, resolution):
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = '3D'
    curve.twist_mode = 'MINIMUM'
    curve.twist_smooth = 0.0
    curve.bevel_mode = 'OBJECT'
    curve.bevel_object = profile_object
    curve.use_fill_caps = False
    curve.use_path = True
    curve.resolution_u = resolution
    return bpy.data.objects.new(name, curve)


def evaluate_probe(curve_object, probe_object, depsgraph):
    curve = curve_object.data
    original = curve.bevel_object
    curve.bevel_object = probe_object
    depsgraph.update()
    evaluated = curve_object.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    vertices = [vertex.co.copy() for vertex in mesh.vertices]
    evaluated.to_mesh_clear()
    curve.bevel_object = original
    readings = []
    for index in range(len(vertices) // 3):
        origin = vertices[3 * index]
        readings.append((origin,
                         vertices[3 * index + 1] - origin,
                         vertices[3 * index + 2] - origin))
    return readings


def measure_basis(curve_object, probe_object, depsgraph):
    points = curve_object.data.splines[0].points
    stored = [point.radius for point in points]
    columns = []
    for index in range(len(points)):
        for other, point in enumerate(points):
            point.radius = 1.0 if other == index else 0.0
        columns.append([reading[1].length for reading in
                        evaluate_probe(curve_object, probe_object, depsgraph)])
    for point, radius in zip(points, stored):
        point.radius = radius
    rows = len(columns[0])
    return [[columns[column][row] for column in range(len(columns))] for row in range(rows)]


def gaussian_solve(matrix, right):
    size = len(right)
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(matrix[row][column]))
        if abs(matrix[pivot][column]) < 1.0e-14:
            matrix[column][column] += 1.0e-9
            pivot = column
        matrix[column], matrix[pivot] = matrix[pivot], matrix[column]
        right[column], right[pivot] = right[pivot], right[column]
        for row in range(column + 1, size):
            factor = matrix[row][column] / matrix[column][column]
            if factor == 0.0:
                continue
            for inner in range(column, size):
                matrix[row][inner] -= factor * matrix[column][inner]
            right[row] -= factor * right[column]
    result = [0.0] * size
    for column in reversed(range(size)):
        total = right[column] - sum(matrix[column][inner] * result[inner]
                                    for inner in range(column + 1, size))
        result[column] = total / matrix[column][column]
    return result


def solve_least_squares(matrix, targets, weights=None):
    rows = len(matrix)
    columns = len(matrix[0])
    if weights is None:
        weights = [1.0] * rows
    normal = [[0.0] * columns for _ in range(columns)]
    for first in range(columns):
        for second in range(columns):
            normal[first][second] = sum(weights[row] * matrix[row][first] * matrix[row][second]
                                        for row in range(rows))
        normal[first][first] += REGULARIZATION
    solutions = []
    for target in targets:
        right = [sum(weights[row] * matrix[row][column] * target[row] for row in range(rows))
                 for column in range(columns)]
        solutions.append(gaussian_solve([row[:] for row in normal], right))
    return solutions


def centerline_parameters(centers):
    values = [0.0]
    for index in range(len(centers) - 1):
        values.append(values[-1] + (centers[index + 1] - centers[index]).length)
    total = values[-1]
    if total <= 1.0e-12:
        return [0.0 for _ in values]
    return [value / total for value in values]


def locate(values, target):
    if target <= values[0]:
        return 0, 0.0
    if target >= values[-1]:
        return len(values) - 2, 1.0
    for index in range(len(values) - 1):
        low, high = values[index], values[index + 1]
        if low <= target <= high:
            span = high - low
            return index, 0.0 if span <= 1.0e-15 else (target - low) / span
    return len(values) - 2, 1.0


def section_places(strand, readings):
    walked = centerline_parameters([reading[0] for reading in readings])
    return [locate(walked, value)
            for value in centerline_parameters(strand.centers)]


def interpolate(values, parameters, target, blend):
    index, factor = locate(parameters, target)
    return blend(values[index], values[index + 1], factor)


def build_targets(strand, values):
    parameters = centerline_parameters(strand.centers)
    positions = []
    widths = []
    directions = []
    for value in values:
        positions.append(interpolate(strand.centers, parameters, value,
                                     lambda a, b, f: a.lerp(b, f)))
        widths.append(interpolate(strand.widths, parameters, value,
                                  lambda a, b, f: a * (1.0 - f) + b * f))
        direction = interpolate(strand.directions, parameters, value,
                                lambda a, b, f: a * (1.0 - f) + b * f)
        tangent = interpolate(strand.tangents, parameters, value,
                              lambda a, b, f: a * (1.0 - f) + b * f)
        if tangent.length <= 1.0e-12:
            tangent = Vector((0.0, 0.0, 1.0))
        tangent = tangent.normalized()
        direction = direction - tangent * direction.dot(tangent)
        if direction.length <= 1.0e-12:
            direction = tangent.orthogonal()
        directions.append(direction.normalized())
    return positions, widths, directions


def blend_readings(readings, places):
    return [(readings[index][0].lerp(readings[index + 1][0], factor),
             readings[index][1].lerp(readings[index + 1][1], factor),
             readings[index][2].lerp(readings[index + 1][2], factor))
            for index, factor in places]


def unwrap(values):
    result = [values[0]]
    for value in values[1:]:
        previous = result[-1]
        while value - previous > math.pi:
            value -= 2.0 * math.pi
        while previous - value > math.pi:
            value += 2.0 * math.pi
        result.append(value)
    return result


def measure_tilt_error(readings, directions):
    deltas = []
    for index, reading in enumerate(readings):
        axis_x, axis_y = reading[1], reading[2]
        if axis_x.length <= 1.0e-12 or axis_y.length <= 1.0e-12:
            deltas.append(deltas[-1] if deltas else 0.0)
            continue
        target = directions[min(index, len(directions) - 1)]
        deltas.append(math.atan2(target.dot(axis_y.normalized()),
                                 target.dot(axis_x.normalized())))
    return deltas


def fit_path(curve_object, strand, probe_object, depsgraph):
    points = curve_object.data.splines[0].points
    basis = measure_basis(curve_object, probe_object, depsgraph)
    values = [index / float(len(basis) - 1) for index in range(len(basis))]
    for _ in range(PARAMETER_ITERATIONS):
        positions, widths, directions = build_targets(strand, values)
        solutions = solve_least_squares(basis, [
            [position.x for position in positions],
            [position.y for position in positions],
            [position.z for position in positions],
            widths,
        ])
        for index, point in enumerate(points):
            point.co = (solutions[0][index], solutions[1][index], solutions[2][index], 1.0)
            point.radius = max(0.0, solutions[3][index])
        depsgraph.update()
        readings = evaluate_probe(curve_object, probe_object, depsgraph)
        if len(readings) != len(basis):
            basis = measure_basis(curve_object, probe_object, depsgraph)
            readings = evaluate_probe(curve_object, probe_object, depsgraph)
        values = centerline_parameters([reading[0] for reading in readings])
    positions, widths, directions = build_targets(strand, values)
    reference = max(widths) if widths else 0.0
    weights = [max(TILT_WEIGHT_FLOOR, width / reference) if reference > 1.0e-12 else 1.0
               for width in widths]
    significant = [index for index, width in enumerate(widths)
                   if reference > 1.0e-12 and width > reference * TILT_REPORT_FRACTION]
    for _ in range(TILT_ITERATIONS):
        deltas = unwrap(measure_tilt_error(
            evaluate_probe(curve_object, probe_object, depsgraph), directions))
        if max(abs(deltas[index]) for index in significant or range(len(deltas))) < 1.0e-4:
            break
        correction = solve_least_squares(basis, [deltas], weights)[0]
        for index, point in enumerate(points):
            point.tilt -= correction[index]
        depsgraph.update()
    readings = evaluate_probe(curve_object, probe_object, depsgraph)
    final = measure_tilt_error(readings, directions)
    residual = max(abs(final[index]) for index in significant or range(len(final)))
    return residual, readings


def swept_rails(readings):
    left = [reading[0] - reading[1] * RAIL_OFFSET for reading in readings]
    right = [reading[0] + reading[1] * RAIL_OFFSET for reading in readings]
    return left, right


def distance_to_polyline(polyline, point):
    if len(polyline) < 2:
        return (point - polyline[0]).length
    best = None
    for index in range(len(polyline) - 1):
        head = polyline[index]
        span = polyline[index + 1] - head
        length = span.length_squared
        if length <= 1.0e-18:
            distance = (point - head).length
        else:
            factor = max(0.0, min(1.0, (point - head).dot(span) / length))
            distance = (point - (head + span * factor)).length
        if best is None or distance < best:
            best = distance
    return best


def nearest_section(rail, point):
    return min(range(len(rail)),
               key=lambda index: (rail[index] - point).length_squared)


def rail_errors(strand, readings):
    errors = [0.0] * len(strand.centers)
    for made, wanted in zip(swept_rails(readings), (strand.left, strand.right)):
        for index, point in enumerate(wanted):
            errors[index] = max(errors[index], distance_to_polyline(made, point))
        for sample in made:
            index = nearest_section(wanted, sample)
            errors[index] = max(errors[index], distance_to_polyline(wanted, sample))
    return errors


def insert_worst_sections(indices, errors, tolerance, budget):
    grown = []
    room = budget - len(indices)
    for position in range(len(indices) - 1):
        low, high = indices[position], indices[position + 1]
        grown.append(low)
        if room <= 0 or max(errors[low:high + 1]) <= tolerance:
            continue
        if high - low >= 2:
            grown.append(max(range(low + 1, high),
                             key=lambda index: (errors[index], -index)))
        elif indices.count(low) < PATH_ORDER - 1 and errors[low] >= errors[high]:
            grown.append(low)
        elif indices.count(high) < PATH_ORDER - 1:
            grown.append(high)
        else:
            continue
        room -= 1
    grown.append(indices[-1])
    return grown


def fit_control_points(curve_object, strand, probe_object, depsgraph,
                       tolerance, resolution):
    def attempt(chosen):
        set_path_spline(curve_object.data,
                        [strand.centers[index] for index in chosen],
                        [strand.widths[index] for index in chosen], resolution)
        residual, readings = fit_path(curve_object, strand, probe_object, depsgraph)
        return residual, readings, rail_errors(strand, readings)

    indices = decimate_indices(strand, tolerance)
    residual, readings, errors = attempt(indices)
    best = (max(errors), list(indices))
    while best[0] > tolerance:
        grown = insert_worst_sections(indices, errors, tolerance,
                                      len(strand.centers))
        if len(grown) == len(indices):
            break
        indices = grown
        residual, readings, errors = attempt(indices)
        if max(errors) >= best[0]:
            break
        best = (max(errors), list(indices))
    if indices != best[1]:
        residual, readings, errors = attempt(best[1])
    return residual, readings


def frames_for_strand(strand, readings):
    if len(readings) < 2:
        return [(Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)))] * len(strand.centers)
    frames = []
    for sampled in blend_readings(readings, section_places(strand, readings)):
        span_x, span_y = sampled[1], sampled[2]
        if span_x.length <= 1.0e-12 or span_y.length <= 1.0e-12:
            for candidate in readings:
                span_x, span_y = candidate[1], candidate[2]
                if span_x.length > 1.0e-12 and span_y.length > 1.0e-12:
                    break
        frames.append((span_x.normalized(), span_y.normalized()))
    return frames


def copy_spline(curve, spline):
    made = curve.splines.new(spline.type)
    made.points.add(len(spline.points) - 1)
    for index, point in enumerate(spline.points):
        made.points[index].co = point.co
        made.points[index].radius = point.radius
        made.points[index].tilt = point.tilt
    made.use_endpoint_u = spline.use_endpoint_u
    made.use_cyclic_u = spline.use_cyclic_u
    made.resolution_u = spline.resolution_u
    made.use_smooth = spline.use_smooth
    made.order_u = spline.order_u
    return made


def merge_curve_objects(members, name):
    first = members[0].data
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = first.dimensions
    curve.twist_mode = first.twist_mode
    curve.twist_smooth = first.twist_smooth
    curve.bevel_mode = first.bevel_mode
    curve.bevel_object = first.bevel_object
    curve.use_fill_caps = first.use_fill_caps
    curve.use_path = first.use_path
    curve.resolution_u = first.resolution_u
    slots = []
    for member in members:
        for material in member.data.materials:
            if material not in slots:
                slots.append(material)
    for material in slots:
        curve.materials.append(material)
    for member in members:
        lookup = {}
        for index, material in enumerate(member.data.materials):
            lookup[index] = slots.index(material)
        for spline in member.data.splines:
            copy_spline(curve, spline).material_index =                 lookup.get(spline.material_index, 0)
    return bpy.data.objects.new(name, curve)


def relink_object(obj, source_collection, target_collection):
    target_collection.objects.link(obj)
    if obj.name in source_collection.objects:
        source_collection.objects.unlink(obj)


def create_leftover_object(name, shells):
    vertices = []
    polygons = []
    for shell in shells:
        for loop in shell:
            start = len(vertices)
            vertices.extend(tuple(point) for point in loop)
            polygons.append(tuple(range(start, len(vertices))))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], polygons)
    mesh.update()
    return bpy.data.objects.new(name, mesh)


def ensure_collection(scene, name):
    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
    if collection.name not in scene.collection.children:
        scene.collection.children.link(collection)
    return collection


def exclude_collection(view_layer, collection):
    layer = view_layer.layer_collection.children.get(collection.name)
    if layer is not None:
        layer.exclude = True


class SHIYUME_OT_HairToPath(bpy.types.Operator):
    """把头发面片转换成 Path（NURBS）曲线。
    每条头发单独一条曲线，并用它自己的横截面作为 Bevel Object，
    截面按每片壳拆成开放样条，所以生成的拓扑和原始面片同构。
    控制点的位置 / Radius / Tilt 由实测 NURBS 基函数最小二乘反解得到，
    保证求值出来的曲线本身贴合原网格，而不是让控制多边形贴合。
    发尖顶点被焊成一个点（或收成一圈更小的环再收成一个点）的封闭管状发片，
    尖端那几层不构成能被行检测认出来的边链，所以要从端环往外按边逐层剥出来，
    每一层折成一条横截面接到梯子两端，焊死的那一点就是零宽度的末端截面 ——
    少了这一步曲线会停在最后一个完整环上，丢掉一整节到发尖的控制点。
    控制点按发片两条边缘的实测偏差自动增删，不需要手调角度阈值：
    先按边缘偏差抽稀，再反复实测扫出来的边缘与原边缘的双向距离并在最差的
    区段补点，直到进入容差或补点不再改善，所以越弯越扭的地方控制点越密。
    多分支头发不支持，会原样导出到 HairToPath_NeedManualSplit 供手动拆分。
    全程不删除任何数据：合并前的单根发丝曲线搬到 HairToPath_MergedStrands，
    截面提不出来的发丝搬到 HairToPath_FailedStrands，反解用的取景探针留在
    HairToPath_Profiles，这三个集合都排除在视图层之外，随时可以翻出来。"""
    bl_idname = "shiyume.hair_to_path"
    bl_label = "头发转路径曲线"
    bl_options = {'REGISTER', 'UNDO'}

    resolution: bpy.props.IntProperty(
        name="曲线分辨率",
        description="Path 曲线的 resolution_u，采样段数 =（控制点数 - 1）× 分辨率",
        default=3, min=1, max=24)

    control_tolerance: bpy.props.FloatProperty(
        name="边缘贴合容差",
        description="发片两条边缘允许偏离原网格的距离，按平均宽度的比例计。"
                    "控制点先按边缘偏差抽稀，再按实测边缘误差自动加密，"
                    "所以越弯越扭的地方控制点越密。调小得到更高精度",
        default=0.10, min=0.0, max=1.0, precision=3)

    split_branches: bpy.props.BoolProperty(
        name="拆分多分支",
        description="对无法作为单条发片提取的面片做 Reeb 分解，按分叉切成独立发丝",
        default=True)

    export_unconverted: bpy.props.BoolProperty(
        name="导出未转换面片",
        description="把多分支等无法转换的面片原样导出成网格，方便手动拆分后重跑",
        default=True)

    solid_section: bpy.props.BoolProperty(
        name="实心截面",
        description="只有单面的发片镜像出反面顶点，保证头发是实心的；"
                    "正反两个截面各自保留成独立的开放样条，表里分离不缝合",
        default=True)

    profile_similarity: bpy.props.FloatProperty(
        name="截面合并阈值",
        description="两条发丝的截面形状差异小于该比例时共用同一个 Profile，"
                    "0 表示每根都独立",
        default=0.30, min=0.0, max=1.0, subtype='FACTOR')

    profile_corner_angle: bpy.props.FloatProperty(
        name="截面折角阈值",
        description="截面上转折超过该角度的顶点算折角，重采样时原位保留不参与均匀化；"
                    "0 表示每个顶点都不许移动，高频细节全保留",
        default=0.0, min=0.0, max=math.pi, subtype='ANGLE')

    merge_shared_curves: bpy.props.BoolProperty(
        name="合并同截面曲线",
        description="指向同一个 Profile 的发丝合并成一条多样条曲线，"
                    "每根发丝仍是独立样条",
        default=True)

    @classmethod
    def poll(cls, context):
        return any(obj.type == 'MESH' for obj in context.selected_objects)

    def execute(self, context):
        scene = context.scene
        sources = [obj for obj in context.selected_objects if obj.type == 'MESH']
        if not sources:
            self.report({'ERROR'}, "没有选中网格物体")
            return {'CANCELLED'}

        curve_collection = ensure_collection(scene, "HairToPath_Curves")
        profile_collection = ensure_collection(scene, "HairToPath_Profiles")
        leftover_collection = ensure_collection(scene, "HairToPath_NeedManualSplit")
        merged_collection = ensure_collection(scene, "HairToPath_MergedStrands")
        failed_collection = ensure_collection(scene, "HairToPath_FailedStrands")

        probe = create_probe_object("HairToPath_FrameProbe")
        profile_collection.objects.link(probe)
        depsgraph = context.evaluated_depsgraph_get()

        built = 0
        skipped = 0
        residuals = []
        shared = []
        grouped = {}
        for source in sources:
            strands, rejected, leftover = collect_strands(source, self.split_branches)
            skipped += len(rejected)
            if leftover and self.export_unconverted:
                unconverted = create_leftover_object(source.name + "_Unconverted", leftover)
                leftover_collection.objects.link(unconverted)
            for order, strand in enumerate(strands):
                label = "%s_S%02d" % (source.name, order)
                curve_object = create_path_curve(label + "_Curve", probe, self.resolution)
                curve_collection.objects.link(curve_object)
                residual, readings = fit_control_points(
                    curve_object, strand, probe, depsgraph,
                    strand.mean_width * self.control_tolerance, self.resolution)
                residuals.append(residual)
                polylines = strand_profile(
                    strand, frames_for_strand(strand, readings),
                    self.profile_corner_angle)
                if polylines is not None and self.solid_section:
                    polylines = solid_outline(polylines)
                if polylines is None:
                    curve_object.data.bevel_object = None
                    relink_object(curve_object, curve_collection, failed_collection)
                    skipped += 1
                    continue
                samples = profile_envelope(polylines)
                profile_object = None
                for stored, existing in shared:
                    if profile_difference(stored, samples) <= self.profile_similarity:
                        profile_object = existing
                        break
                if profile_object is None:
                    profile_object = create_profile_object(
                        "HairToPath_Profile_%02d" % len(shared), polylines)
                    profile_collection.objects.link(profile_object)
                    shared.append((samples, profile_object))
                curve_object.data.bevel_object = profile_object
                curve_object.parent = profile_object
                curve_object.matrix_parent_inverse =                     profile_object.matrix_world.inverted()
                for material in source.data.materials:
                    curve_object.data.materials.append(material)
                grouped.setdefault(profile_object.name, []).append(curve_object)
                built += 1

        merged = 0
        if self.merge_shared_curves:
            for _, profile_object in shared:
                members = grouped.get(profile_object.name, [])
                if not members:
                    continue
                whole = merge_curve_objects(
                    members, profile_object.name.replace("_Profile_", "_Curve_"))
                curve_collection.objects.link(whole)
                whole.parent = profile_object
                whole.matrix_parent_inverse = profile_object.matrix_world.inverted()
                for member in members:
                    relink_object(member, curve_collection, merged_collection)
                merged += len(members) - 1
        depsgraph.update()
        exclude_collection(context.view_layer, profile_collection)
        exclude_collection(context.view_layer, merged_collection)
        exclude_collection(context.view_layer, failed_collection)
        ranked = sorted(residuals)
        median = ranked[len(ranked) // 2] if ranked else 0.0
        worst = ranked[-1] if ranked else 0.0
        self.report({'INFO'}, "生成 %d 根发丝合并为 %d 条曲线，%d 个截面，跳过 %d 片，"
                    "Tilt 残差 中位 %.1f 度 / 最大 %.1f 度，未删除任何物体" % (
                        built, built - merged, len(shared), skipped,
                        math.degrees(median), math.degrees(worst)))
        return {'FINISHED'} if built else {'CANCELLED'}
