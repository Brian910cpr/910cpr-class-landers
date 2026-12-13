"""Final-byte selector validation; no publication side effects."""
import json
import math
import re
import unittest

FORBIDDEN = frozenset('layereddiagnostics rejectedcoursestarttimes sourceeventid sourceids sourcerow rawsource projectedsources studentemail studentphone studentname roster registrationcountsource sourcesessionids edgeids matchedcontainerid'.split())
SOURCE_KEYS = frozenset('role start end courseId resource countAvailable registeredCount'.split())
ISSUE_REASONS = {'missing_directional_travel_rule', 'availability_coverage_unknown'}


def findings(payload):
    result = set()
    stack = [payload]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if re.sub('[^a-z0-9]', '', key.lower()) in FORBIDDEN:
                    result.add('internal_field')
                stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
        elif item == 'private_occupancy_not_public_anchor':
            result.add('private_reason')
    if not isinstance(payload, dict):
        return tuple(sorted(result | {'schema', 'geometry', 'sources', 'issues'}))
    if payload.get('schemaVersion') != 'selector-resolved-availability.v1':
        result.add('schema')
    landscape = payload.get('layeredLandscape')
    if not isinstance(landscape, dict):
        landscape = {}
    if landscape.get('schemaVersion') != 'public-layered-landscape.v1' or landscape.get('occupiedBlocks') != []:
        result.add('geometry')
    sources = landscape.get('sources')
    if not isinstance(sources, list):
        result.add('sources')
    else:
        for row in sources:
            if (not isinstance(row, dict) or set(row) != SOURCE_KEYS
                or row['role'] not in ('anchor', 'blocking')
                or not all(isinstance(row[k], str) for k in ('start', 'end', 'courseId'))
                or (row['resource'] is not None and not isinstance(row['resource'], str))
                or type(row['countAvailable']) is not bool
                or (row['registeredCount'] is not None and (type(row['registeredCount']) is not int or row['registeredCount'] < 0))):
                result.add('source_shape')
    issues = payload.get('reconciliationIssues')
    if not isinstance(issues, list):
        result.add('issues')
    else:
        for row in issues:
            if (not isinstance(row, dict) or not set(row) <= {'reason', 'start'}
                or row.get('reason') not in tuple(ISSUE_REASONS)
                or ('start' in row and (not isinstance(row['start'], str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', row['start'])))):
                result.add('issue_shape')
    return tuple(sorted(result))


def require_public_boundary(payload):
    """Call after loading final serialized JSON; error contains fixed labels only."""
    problems = findings(payload)
    if problems:
        raise ValueError('public selector boundary: ' + ','.join(problems))


def parse_public_selector(raw: bytes):
    """Strict UTF-8 and JSON, then structural privacy on the same parsed value."""
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate_key')
            result[key] = value
        return result

    def finite_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError('nonfinite_number')
        return value

    def reject_constant(token):
        raise ValueError('nonfinite_number')

    try:
        payload = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys,
                             parse_float=finite_float, parse_constant=reject_constant)
    except (ValueError, RecursionError, OverflowError):
        # JSON decoder exceptions may include source values; never echo them.
        raise ValueError('public selector boundary: invalid_wire_json') from None
    require_public_boundary(payload)
    return payload


class BoundaryTests(unittest.TestCase):
    def base(self):
        return {'schemaVersion':'selector-resolved-availability.v1', 'layeredLandscape':{'schemaVersion':'public-layered-landscape.v1','occupiedBlocks':[], 'sources':[{'role':'anchor','start':'2030-01-01T11:30','end':'2030-01-01T13:30','courseId':'fixture','resource':None,'countAvailable':True,'registeredCount':1}]},'reconciliationIssues':[], 'dates':[]}

    def test_valid(self):
        require_public_boundary(self.base())

    def test_nested_fields(self):
        for field in ('source_session_ids','EDGE_IDS','student-name','matchedContainerId','layeredDiagnostics'):
            p = self.base(); p['dates'] = [{'nested':[{field:'fixture'}]}]
            self.assertEqual(findings(p), ('internal_field',))

    def test_source_types(self):
        for key, value in [('registeredCount', True),('registeredCount', -1),('registeredCount', 1.5),('countAvailable', 1),('resource', {}),('role', []),('start', None)]:
            p = self.base(); p['layeredLandscape']['sources'][0][key] = value
            self.assertEqual(findings(p), ('source_shape',))

    def test_missing_source_key(self):
        p = self.base(); del p['layeredLandscape']['sources'][0]['resource']
        self.assertEqual(findings(p), ('source_shape',))

    def test_bad_issues(self):
        for row in ({'reason':{}},{'reason':'availability_coverage_unknown','start':'2030-01-01T01:00'},{'reason':'availability_coverage_unknown','other':'fixture'}):
            p = self.base(); p['reconciliationIssues'] = [row]
            self.assertEqual(findings(p), ('issue_shape',))

    def test_allowed_issue(self):
        p = self.base(); p['reconciliationIssues'] = [{'reason':'availability_coverage_unknown','start':'2030-01-01'}]
        require_public_boundary(p)

    def test_reason_any_depth_and_geometry(self):
        p = self.base(); p['dates'] = [[['private_occupancy_not_public_anchor']]]; p['layeredLandscape']['occupiedBlocks'] = [{}]
        self.assertEqual(findings(p), ('geometry','private_reason'))

    def test_error_redacted(self):
        p = self.base(); p['dates'] = [{'studentName':'fixture-sensitive-value'}]
        with self.assertRaisesRegex(ValueError, '^public selector boundary: internal_field$'):
            require_public_boundary(p)

    def test_strict_wire(self):
        base = json.dumps(self.base()).encode('utf-8')
        self.assertEqual(parse_public_selector(base), self.base())
        for value in (
            b'{"dates":[{"studentName":"fixture"}],'+base[1:],
            b'{"da\\u0074es":[{"studentName":"fixture"}],'+base[1:],
            base[:-1]+b',"number":NaN}',
            base[:-1]+b',"number":Infinity}',
            base[:-1]+b',"number":1e999}',
            b'\\xff', b'{"fixture":', base+b'{}',
        ):
            with self.subTest(value=value[:12]):
                with self.assertRaisesRegex(ValueError, '^public selector boundary: invalid_wire_json
        self.assertEqual(findings(None), ('geometry','issues','schema','sources'))


if __name__ == '__main__':
    unittest.main()
):
                    parse_public_selector(value)

    def test_non_object(self):
        self.assertEqual(findings(None), ('geometry','issues','schema','sources'))


if __name__ == '__main__':
    unittest.main()
