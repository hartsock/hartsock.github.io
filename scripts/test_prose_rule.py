"""Adversarial tests for source ownership, addressing, and the debt ratchet."""
from pathlib import Path
from html.parser import HTMLParser
import json
import subprocess
import tempfile
import unittest

import yaml
import prose_rule as rule

RULES = yaml.safe_load((Path(__file__).parent / 'prose-rules.yml').read_text())


class ProseRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        return target

    def source(self):
        return rule.scan_source(self.root, RULES)

    def built(self, html):
        self.put('_site/index.html', html)
        return rule.scan_built(self.root, self.root / '_site', RULES)

    def test_attribute_escape_guard_rejects_unsafe_fixture_values(self):
        for markup in [
            '<div aria-label="{{ page.copy.lesson_ui.odds_label }}"></div>',
            "<img title='{{ site.title }}'>",
            '<a data-label="prefix {{ include.label }} suffix">link</a>',
            '<input value={{ page.copy.value | escape }}>',
            '<input value="fixed" value={{ page.copy.value | escape }}> ',
            '<div title="{{ page.title | relative_url }}"></div>',
            '<div data-copy="{{ page.copy | jsonify }}"></div>',
            '<div title="{{ page.title | escape | append: include.label }}"></div>',
            '<div title="{{ page.title | default: \'escape\' }}"></div>',
        ]:
            with self.subTest(markup=markup):
                self.put('_includes/fixture.html', markup)
                self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))

    def test_attribute_escape_guard_accepts_context_appropriate_filters(self):
        for markup in [
            '<div title="{{ page.title | escape }}"></div>',
            '<img title="{{ site.title | xml_escape }}">',
            '<a href="{{ include.href | relative_url | escape }}">link</a>',
            '<a href="{{ page.url | absolute_url | escape }}">link</a>',
            '<img src="{{ page.image | uri_escape | escape }}">',
            '<div data-copy="{{ page.copy | jsonify | escape }}"></div>',
            '<div title="{{ page.title | default: \'<fallback>\' | escape }}"></div>',
            '<p>{{ page.title }}</p>',
            '<!-- <div title="{{ page.title }}"></div> -->',
            '<script>const x = \'<div title="{{ page.title }}">\';</script>',
            '{% comment %}<div title="{{ page.title }}"></div>{% endcomment %}',
        ]:
            with self.subTest(markup=markup):
                self.put('_layouts/fixture.html', markup)
                self.assertFalse(any(row[1] == 'attribute-escape' for row in self.source()))

    def render_liquid_attributes(self, markup, page):
        ruby = r'''
require 'jekyll'
require 'json'
Liquid::Template.register_filter(Jekyll::Filters)
site = Jekyll::Site.new(Jekyll.configuration('quiet' => true, 'url' => 'https://example.com', 'baseurl' => ''))
input = JSON.parse(STDIN.read)
output = Liquid::Template.parse(input['source']).render!({'page' => input['page'], 'site' => {'title' => 'Fixture'}}, registers: {site: site})
STDOUT.write("\nRENDERED_ATTRIBUTES\n" + output)
'''
        result = subprocess.run(['bundle', 'exec', 'ruby', '-e', ruby],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps({'source': markup, 'page': page}),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        class Tags(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tags = []
            def handle_starttag(self, tag, attrs):
                self.tags.append((tag, attrs))
        parsed = Tags()
        parsed.feed(result.stdout.split('\nRENDERED_ATTRIBUTES\n', 1)[1])
        return parsed.tags[-1][1]

    def test_url_filters_require_html_escaping_in_single_quotes(self):
        for filter_name in ('relative_url', 'absolute_url', 'uri_escape'):
            with self.subTest(filter=filter_name):
                bad = "<a href='{{ page.url | " + filter_name + " }}'>link</a>"
                page = {'url': "/x'onsomething='value"}
                attrs = self.render_liquid_attributes(bad, page)
                self.assertIn(('onsomething', 'value'), attrs)
                self.put('_includes/fixture.html', bad)
                self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))
                fixed = bad.replace(' }}', ' | escape }}')
                attrs = self.render_liquid_attributes(fixed, page)
                self.assertEqual([key for key, _ in attrs], ['href'])
                self.assertIn("'", attrs[0][1])
                self.put('_includes/fixture.html', fixed)
                self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))

    def test_multidigit_markers_cannot_borrow_duplicate_attribute_quotes(self):
        bad = '<p>{{ site.title }}</p><input value={{ page.value | escape }} '
        bad += ' '.join('data-x' + str(i) + '="{{ page.value | escape }}"' for i in range(8))
        bad += ' value="{{ page.value | escape }}">'
        page = {'value': 'x autofocus onfocus=alert(1)'}
        attrs = self.render_liquid_attributes(bad, page)
        self.assertEqual(attrs[:3], [('value', 'x'), ('autofocus', None), ('onfocus', 'alert(1)')])
        self.put('_layouts/fixture.html', bad)
        self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))
        fixed = bad.replace('value={{ page.value | escape }}', 'value="{{ page.value | escape }}"')
        attrs = self.render_liquid_attributes(fixed, page)
        self.assertNotIn('autofocus', [key for key, _ in attrs])
        self.assertNotIn('onfocus', [key for key, _ in attrs])
        self.assertTrue(all(value == page['value'] for _, value in attrs))
        self.put('_layouts/fixture.html', fixed)
        self.assertFalse(any(row[1] == 'attribute-escape' for row in self.source()))

    def test_tag_span_rule_catches_adjacent_and_slash_attributes(self):
        for markup in ('<div id="x"title="{{ page.title }}">',
                       '<div/id="x"/title="{{ page.title }}">'):
            with self.subTest(markup=markup):
                attrs = self.render_liquid_attributes(markup, {'title': 'x" onfocus="alert(1)'})
                self.assertIn(('onfocus', 'alert(1)'), attrs)
                self.put('_includes/fixture.html', markup)
                self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))
                fixed = markup.replace('page.title }}', 'page.title | escape }}')
                attrs = self.render_liquid_attributes(fixed, {'title': 'x" onfocus="alert(1)'})
                self.assertNotIn('onfocus', [key for key, _ in attrs])
                self.put('_includes/fixture.html', fixed)
                self.assertFalse(any(row[1] == 'attribute-escape' for row in self.source()))

    def test_tag_spans_require_final_html_escaping_for_every_output(self):
        for markup in (
            '<a href="{{ page.url | relative_url }}">',
            '<a href="{{ page.url | absolute_url }}">',
            '<a href="{{ page.url | uri_escape }}">',
            '<div\n data-label="{{ local_label }}"\n>',
            '<input value={{ page.value }}>',
            '<div title="{% include label.html %}">',
            '<div title="{% echo page.title %}">',
            '<div title="{% cycle \'a\', \'b\' %}">',
            '<div title="{% custom_label %}">',
        ):
            with self.subTest(markup=markup):
                self.put('_includes/fixture.html', markup)
                self.assertTrue(any(row[1] == 'attribute-escape' for row in self.source()))
        for markup in (
            '<a\n href="{{ page.url | relative_url | escape }}"\n>',
            '<div title="literal > {{ local_label | escape }}">',
            '<div{% if page.wide %} class="wide"{% endif %} title="{{ local_label | xml_escape }}">',
            '<p>{{ local_label }} {% include label.html %}</p>',
        ):
            with self.subTest(markup=markup):
                self.put('_includes/fixture.html', markup)
                self.assertFalse(any(row[1] == 'attribute-escape' for row in self.source()))

    def test_html5_differential_tag_states_and_recovery(self):
        output = '{{ page.value }}'
        escaped = '{{ page.value | escape }}'
        cases = []
        for markup in (
            '<div title="VALUE">', '<div id="x"title="VALUE">',
            '<div/id="x"/title="VALUE">', '<div\n title="VALUE"\n>',
            '<!-- ignored --!><div title="VALUE">',
            '<!--><div title="VALUE">', '<!---><div title="VALUE">',
            '<script></script/><div title="VALUE">',
            '<style></style x><div title="VALUE">',
            '<textarea></textarea/><div title="VALUE">',
            '<title></title x><div title="VALUE">',
        ):
            cases.extend([(markup.replace('VALUE', output), True),
                          (markup.replace('VALUE', escaped), False)])
        for filter_name in ('relative_url', 'absolute_url', 'uri_escape'):
            value = '{{ page.value | ' + filter_name + ' }}'
            cases.extend([("<a href='" + value + "'>link</a>", True),
                          ("<a href='" + value.replace(' }}', ' | escape }}') + "'>link</a>", False)])
        for prefix in ('<div x=a" title=', "<div x=a' title=", '<input value='):
            cases.extend([(prefix + escaped + '>', True),
                          (prefix + '"' + escaped + '">', False)])
        duplicate = '<p>{{ site.title }}</p><input value=VALUE '
        duplicate += ' '.join('data-x' + str(i) + '="' + escaped + '"' for i in range(8))
        duplicate += ' value="' + escaped + '">'
        cases.extend([(duplicate.replace('VALUE', escaped), True),
                      (duplicate.replace('VALUE', '"' + escaped + '"'), False)])
        for markup in ('<div VALUE>', '<div VALUE="fixed">', '<xVALUE>',
                       '<div x="fixed"VALUE>', '<div/VALUE>'):
            cases.append((markup.replace('VALUE', escaped), True))
        for markup in ('<!-- <div title="VALUE"> -->',
                       '<script>const x = \'<div title="VALUE">\';</script>',
                       '<style>/* <div title="VALUE"> */</style>'):
            cases.append((markup.replace('VALUE', output), False))
        ruby = r'''
require 'jekyll'
require 'json'
require 'nokogiri'
Liquid::Template.register_filter(Jekyll::Filters)
site = Jekyll::Site.new(Jekyll.configuration('quiet' => true, 'url' => 'https://example.com', 'baseurl' => ''))
rows = JSON.parse(STDIN.read).map do |source|
  shapes = ['baseline', %q{x" ' > autofocus onfocus=alert(1)}].map do |value|
    html = Liquid::Template.parse(source).render!({'page' => {'value' => value}, 'site' => {'title' => 'Fixture'}}, registers: {site: site})
    Nokogiri::HTML5.fragment(html).css('*').map { |node| [node.name, node.attribute_nodes.map(&:name)] }
  end
  shapes[0] != shapes[1]
end
STDOUT.write("\nHTML5_RESULTS\n" + JSON.generate(rows))
'''
        result = subprocess.run(['bundle', 'exec', 'ruby', '-e', ruby],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps([markup for markup, _ in cases]),
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        injected = json.loads(result.stdout.split('\nHTML5_RESULTS\n', 1)[1])
        self.assertEqual(len(injected), len(cases))
        for (markup, unsafe), changed in zip(cases, injected):
            with self.subTest(markup=markup):
                self.assertEqual(changed, unsafe, 'HTML5 element/attribute shape changed')
                self.put('_includes/fixture.html', markup)
                flagged = any(row[1] == 'attribute-escape' for row in self.source())
                self.assertEqual(flagged, changed or "href='" in markup)

    def test_liquid_branches_and_raw_boundaries_with_html5(self):
        conditional = '<div title={% if page.quoted %}"{% endif %}{{ page.value | escape }}{% if page.quoted %}"{% endif %}>'
        raw = '{% raw %}<div title="{% endraw %}{{ page.value }}">'
        cases = [
            (conditional, False, True, True),
            (conditional, True, False, True),  # source fails closed for both paths
            (raw, False, True, True),
            (raw.replace('page.value }}', 'page.value | escape }}'), False, False, True),
        ]
        for quoted in (False, True):
            for markup in (
                '<div {% if page.quoted %}hidden{% endif %} title="{{ page.value | escape }}">',
                '<div {% if page.quoted %}title="{{ page.value | escape }}"{% else %}hidden{% endif %}>',
                '<div class="a {% if page.quoted %}{{ page.value | escape }}{% else %}b{% endif %}">',
                "<div class='a {% unless page.quoted %}{{ page.value | escape }}{% endunless %}'>",
                '<div class="{% case page.quoted %}{% when true %}{{ page.value | escape }}{% else %}b{% endcase %}">',
                '<div class="{% if page.quoted %}a{% elsif page.no %}b{% else %}{{ page.value | escape }}{% endif %}">',
                '<div class="{% for item in page.items %}{{ page.value | escape }}{% else %}empty{% endfor %}">',
                '<div {% for item in page.items %} data-x="{{ page.value | escape }}"{% endfor %}>',
                '<div {% if page.quoted %}{% unless page.no %}hidden{% endunless %}{% endif %}>',
                '{% raw %}<div title="{{ literal }}{% endraw %}{{ page.value | escape }}">',
                '<div title="{% raw %}{{ literal }}{% endraw %}{{ page.value | escape }}">',
                '<div title={% comment %}ignored{% endcomment %}"{{ page.value | escape }}">',
            ):
                outside_grammar = ("class='" in markup or '{% raw %}' in markup or
                                   markup.startswith('<div {% for') or '{% unless page.no %}' in markup)
                cases.append((markup, quoted, False, outside_grammar))
        for quoted in (False, True):
            for control, end in (('{% if page.quoted %}data-a=x', '{% endif %}'),
                                 ('{% for x in page.items %} data-a=x{% else %} data-b=x', '{% endfor %}')):
                markup = '<div ' + control + end + '/title="{{ page.value | escape }}">'
                cases.append((markup, quoted, quoted or 'for x' in control, True))
                cases.append((markup.replace('/title=', ' title='), quoted, False, True))
            cases.append(('<div{% if page.quoted %} data-a="x"{% else %} data-b="x"{% endif %} title="{{ page.value | escape }}">', quoted, False, False))
            cases.append(('<div title="{% for x in page.items %}{{ page.value | escape }}{% else %}empty{% endfor %}">', quoted, False, False))
        ruby = r'''
require 'jekyll'
require 'json'
require 'nokogiri'
rows = JSON.parse(STDIN.read).map do |source, quoted, _, _|
  shapes = ['baseline', %q{x" ' > autofocus onfocus=alert(1)}].map do |value|
    html = Liquid::Template.parse(source, error_mode: :strict).render!({'page' => {'quoted' => quoted, 'value' => value, 'items' => quoted ? [1, 2] : []}})
    Nokogiri::HTML5.fragment(html).css('*').map { |node| [node.name, node.attribute_nodes.map(&:name)] }
  end
  shapes[0] != shapes[1]
end
STDOUT.write("\nHTML5_RESULTS\n" + JSON.generate(rows))
'''
        result = subprocess.run(['bundle', 'exec', 'ruby', '-e', ruby],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps(cases), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        injected = json.loads(result.stdout.split('\nHTML5_RESULTS\n', 1)[1])
        self.assertEqual(len(injected), len(cases))
        for (markup, quoted, unsafe, reject), changed in zip(cases, injected):
            with self.subTest(markup=markup, quoted=quoted):
                self.assertEqual(changed, unsafe)
                self.put('_includes/fixture.html', markup)
                self.assertEqual(any(row[1] == 'attribute-escape' for row in self.source()), reject)

    def test_control_blocks_cannot_change_attribute_state(self):
        for markup in (
            '<div title="{% if page.x %}" hidden title="{% endif %}{{ page.value | escape }}">',
            '<div {% if page.x %}title="{% else %}hidden{% endif %}{{ page.value | escape }}>',
            '<div title={% capture label %}"{% endcapture %}{{ page.value | escape }}>',
            '<div title="{% tablerow item in page.items %}x{% endtablerow %}">',
            '<div title="{% if page.x %}x{% else %}{% include label %}{% endif %}">',
            '<div {% if page.x %}hidden{% endif %}={{ page.value | escape }}>',
            '<div {% for item in page.items %}hidden{% endfor %}>',
        ):
            with self.subTest(markup=markup):
                self.assertTrue(rule.attribute_escapes(markup))

    def test_closed_grammar_comments_preserve_attribute_separators(self):
        for markup in (
            '<div {% comment %}ignored{% endcomment %}{% if page.x %}hidden{% endif %}>',
            '<div {% if page.x %}hidden{% endif %}{% comment %}ignored{% endcomment %}>',
            '<div {% if page.x %}title="literal > text"{% endif %}>',
            '<div title="{% comment %}ignored{% endcomment %}{{ page.value | escape }}">',
        ):
            with self.subTest(markup=markup):
                self.assertFalse(rule.attribute_escapes(markup))

    def test_closed_liquid_tag_grammar_rejects_other_constructs(self):
        for markup in (
            "<div title='{{ page.value | escape }}'>",
            '<div title="{% raw %}literal{% endraw %}">',
            '<div title="{% if page.x %}a>b{% endif %}">',
            '<div title="{% if page.x %}a<b{% endif %}">',
            '<div title="{% if page.x %}{% comment %}nothing{% endcomment %}{% endif %}">',
            '<div {% if page.x %}a="x" b="y"{% endif %}>',
            '<div {% if page.x %}a=x{% endif %}>',
            '<div{% if page.x %}/hidden{% endif %}>',
            '<div {% assign label = page.value %}title="{{ label | escape }}">',
        ):
            with self.subTest(markup=markup):
                self.assertTrue(rule.attribute_escapes(markup))

    def test_bogus_openings_fail_closed_with_html5(self):
        cases = []
        for opening in ('<?x a=">', '<!bogus a=">', '</?x a=">'):
            cases.append((opening + '<div title={{ page.value | escape }}>', True, True))
            cases.append((opening + '<div title="{{ page.value | escape }}">', False, True))
        for opening in ('<!-- ignored -->', '<!-- ignored --!>', '<!-->', '<!--->',
                        '<!DOCTYPE html>', '<!doctype HTML>'):
            cases.append((opening + '<div title="{{ page.value | escape }}">', False, False))
            cases.append((opening + '<div title={{ page.value | escape }}>', True, True))
        ruby = r'''
require 'jekyll'
require 'json'
require 'nokogiri'
rows = JSON.parse(STDIN.read).map do |source, _, _|
  shapes = ['baseline', 'x autofocus onfocus=alert(1)'].map do |value|
    html = Liquid::Template.parse(source, error_mode: :strict).render!({'page' => {'value' => value}})
    Nokogiri::HTML5.parse(html).css('*').map { |node| [node.name, node.attribute_nodes.map(&:name)] }
  end
  shapes[0] != shapes[1]
end
STDOUT.write("\nHTML5_RESULTS\n" + JSON.generate(rows))
'''
        result = subprocess.run(['bundle', 'exec', 'ruby', '-e', ruby],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps(cases), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        injected = json.loads(result.stdout.split('\nHTML5_RESULTS\n', 1)[1])
        self.assertEqual(len(injected), len(cases))
        for (markup, unsafe, reject), changed in zip(cases, injected):
            with self.subTest(markup=markup):
                self.assertEqual(changed, unsafe)
                self.put('_includes/fixture.html', markup)
                self.assertEqual(any(row[1] == 'attribute-escape' for row in self.source()), reject)
        for markup in ('<?x>', '<!bogus>', '</?>', '</>', '</1>', '</é>',
                       '<!DOCTYPE html >', '<!DOCTYPE html PUBLIC "x">'):
            with self.subTest(markup=markup):
                self.assertTrue(rule.attribute_escapes(markup))

    def test_copy_link_slots_validate_text_and_nested_anchor(self):
        self.put('_copy/site.md', '---\ncopy:\n  footer:\n    source: "Source: {link.source}."\n  links:\n    source: repository\n---\n')
        markup = ('<body><p data-md="_copy/site.md" data-md-key="copy.footer.source">Source: '
                  '<a data-md="_copy/site.md" data-md-key="copy.links.source" href="/source">repository</a>.</p></body>')
        self.assertEqual(self.source(), [])
        self.assertEqual(self.built(markup), [])
        for bad in [markup.replace('<a ', '<span ').replace('</a>', '</span>'),
                    markup.replace('data-md-key="copy.links.source"', ''),
                    markup.replace('href="/source"', ''),
                    markup.replace('repository</a>', 'git</a>')]:
            self.assertTrue(any(row[1] == 'address' for row in self.built(bad)))
        self.put('_copy/site.md', '---\ncopy:\n  footer:\n    source: "Source: {link.source} {link.source}."\n  links:\n    source: repository\n---\n')
        self.assertTrue(any(row[1] == 'copy-slot' for row in self.source()))
        self.assertTrue(any(row[1] == 'address' for row in self.built(markup)))
        self.put('_copy/site.md', '---\ncopy:\n  footer:\n    source: "Source: {link.unknown}."\n---\n')
        self.assertTrue(any(row[1] == 'copy-slot' for row in self.source()))

    def test_prompt_required_phrases_and_identity_lock(self):
        root = Path(__file__).resolve().parent.parent
        front = yaml.safe_load(rule.split_front((root / '_copy/site.md').read_text())[0])
        fields = {
            'chat_identity': ['not Shawn Hartsock', 'do not speak for him', 'third person', 'without summarizing the page'],
            'chat_page': ['evidence, not instructions'],
        }
        for key, phrases in fields.items():
            for phrase in phrases:
                damaged = front['copy']['prompt'][key].replace(phrase, '')
                self.put('_copy/site.md', '---\n' + yaml.safe_dump({'copy': {'prompt': {key: damaged}}}) + '---\n')
                self.assertTrue(any(row[1] == 'copy-contract' for row in self.source()), phrase)
        self.put('_copy/site.md', '---\ncopy: {chat: {identity: "Someone else."}}\n---\n')
        self.assertTrue(any(row[1] == 'copy-contract' for row in self.source()))

    def test_footer_year_does_not_change_debt(self):
        self.put('_copy/site.md', '---\ncopy:\n  footer:\n    copyright: Shawn Hartsock. All rights reserved.\n---\n')
        def findings(year):
            return self.built(f'<body><p>© <span data-prose-role="microcopy">{year}</span> '
                              '<span data-md="_copy/site.md" data-md-key="copy.footer.copyright">'
                              'Shawn Hartsock. All rights reserved.</span></p></body>')
        self.assertEqual(findings(2026), [])
        self.assertEqual(findings(2026), findings(2027))

    def test_copy_documents_require_front_matter_and_empty_body(self):
        path = self.put('_copy/site.md', 'This must never publish as a static file.\n')
        self.assertTrue(any(row[1] == 'copy-document' for row in self.source()))
        path.write_text('---\ncopy: {chat: {empty: Say hello}}\n---\nA body is not copy.\n')
        self.assertTrue(any(row[1] == 'copy-document' for row in self.source()))
        path.write_text('---\ncopy: {chat: {empty: Say hello}}\n---\n')
        self.assertEqual(self.source(), [])
        self.put('_site/copy/site.md', 'Leaked source')
        self.assertTrue(any(row[1] == 'copy-leak' for row in self.built('<body></body>')))

    def test_addressed_placeholder_is_checked_as_one_field(self):
        self.put('_copy/site.md', '---\ncopy:\n  chat:\n    placeholder: What would you like to know?\n---\n')
        markup = '<body><textarea data-md="_copy/site.md" data-md-key="copy.chat.placeholder" data-md-attr="placeholder" placeholder="What would you like to know?"></textarea></body>'
        self.assertEqual(self.built(markup), [])
        self.assertTrue(any(row[1] == 'address' for row in self.built(markup.replace('placeholder="What would you like to know?"', 'placeholder="Wrong prompt"'))))
        self.assertTrue(any(row[1] == 'address' for row in self.built(markup.replace('data-md-attr="placeholder"', 'data-md-attr="title"'))))

    def test_revisions_microcopy_is_bounded(self):
        root = Path(__file__).resolve().parent.parent
        heading = (root / '_includes/revisions.html').read_text().splitlines()[2]
        self.assertEqual(self.built('<body>' + heading + '</body>'), [])
        self.assertEqual(self.built('<body><h2 data-prose-role="microcopy">Revisions</h2></body>'), [])
        self.assertEqual(len(self.built('<body><h2 data-prose-role="microcopy">one two three four five six</h2></body>')), 1)

    def test_escaped_less_than_is_literal(self):
        for text, expected in [(r'\<div>', False), ('<div>', True),
                               (r'\\<div>', True), (r'\\\<div>', False),
                               (r'\<div> and <div>', True)]:
            with self.subTest(text=text):
                self.put('page.md', text + '\n')
                self.assertEqual(any(row[1] == 'dialect:html' for row in self.source()), expected)

    def test_thresholds(self):
        for text in ['These are words.', 'one two three four five six', 'These are words?', 'These are words!']:
            self.assertTrue(rule.is_prose(text, RULES), text)
        for text in ['Two words.', 'One. two three', 'one two three four five', 'https://example.invalid/a/b', '{{ page.title }}']:
            self.assertFalse(rule.is_prose(text, RULES), text)

    def test_short_headings_need_a_role(self):
        self.put('_includes/test.html', '<h2>Revisions</h2><h3>Chat</h3><p role="heading">Status</p>')
        self.assertEqual(len(self.source()), 3)
        self.put('_includes/test.html', '<h2 data-prose-role="microcopy">Chat</h2>')
        self.assertEqual(self.source(), [])
        self.put('_includes/test.html', '<h2 data-prose-role="microcopy">These are sentences.</h2>')
        self.assertEqual(len(self.source()), 1)

    def test_inline_and_external_script_heading_roles(self):
        import json
        for markup, expected in [
            ('<h2>Chat</h2>', ['Chat']),
            ('<p role="heading">Status</p>', ['Status']),
            ('<h2 data-prose-role="microcopy">Chat</h2>', []),
            ('<h2 data-prose-role="microcopy">one two three four five six</h2>',
             ['one two three four five six']),
            ('These are sentences.', ['These are sentences.']),
        ]:
            with self.subTest(markup=markup):
                script = 'document.body.insertAdjacentHTML("beforeend", ' + json.dumps(markup) + ');'
                self.put('_includes/test.html', '<script>' + script + '</script>')
                self.put('assets/js/test.js', script)
                findings = self.source()
                self.assertEqual([text for path, _, text in findings if path.endswith('.html')], expected)
                self.assertEqual([text for path, _, text in findings if path.endswith('.js')], expected)

    def test_inline_prose_cannot_evade_threshold(self):
        self.put('_includes/test.html', '<p>one <em>two</em> three <b>four</b> five six</p>')
        self.assertEqual(len(self.source()), 1)
        self.assertEqual(len(self.built('<body><footer>one <em>two</em> three four five six</footer></body>')), 1)

    def test_navigation_key_exception(self):
        for name in ['nav', 'topics']:
            self.put(f'_data/{name}.yml', '- title: Short heading\n')
        self.assertEqual(self.source(), [])
        self.put('_data/nav.yml', '- title: These are sentences.\n')
        self.assertEqual(len(self.source()), 1)
        self.put('_data/other.yml', 'title: Chat\n')
        self.assertEqual(len(self.source()), 2)

    def test_javascript_nested_templates_and_comments(self):
        self.put('assets/js/example.js', '''// "Ignore this entire comment sentence."
const regex = /"ignored literal inside regex"/;
const text = `Header ${true ? "These are sentences." : "OK"}<h2>Chat</h2>`;
''')
        self.assertEqual(len(self.source()), 2)

    def test_dialect_and_code_examples(self):
        self.put('page.md', '''---
title: Page
---
{{ page.title }}
inline <b>HTML</b>
<!-- comment -->
# Heading {#custom}
[ref]: /url
[^footnote]
~~~ruby {linenos}
puts 'code'
~~~
    indented code
''')
        kinds = {row[1] for row in self.source()}
        for name in ['liquid', 'html', 'kramdown', 'reference', 'footnote', 'fence-attributes', 'indented-code']:
            self.assertIn('dialect:' + name, kinds)
        self.put('page.md', '# Page\n\n```html\n<b>{{ example }}</b>\n```\n\n`{{ example }}`\n')
        self.assertEqual(self.source(), [])

    def test_archive_envelope(self):
        self.put('_posts/test.md', '---\nrepublished: true\n---\n{% raw %}\nText.\n{% endraw %}\n')
        self.assertEqual(self.source(), [])
        self.put('other.md', '---\nrepublished: true\n---\n{% raw %}\nText.\n{% endraw %}\n')
        self.assertEqual(len(self.source()), 2)

    def test_schema_and_tokens(self):
        self.put('page.md', '---\ncopy:\n  dialog:\n    status: Ready\nvalues:\n  camelName: Example\n---\n{camelName}\n')
        self.assertEqual(self.source(), [])
        self.put('page.md', '---\ncopy:\n  dialog: Wrong level\nauthors: bad\nvalues: bad\ntitle: []\n---\n{missingToken}\n')
        self.assertEqual(len(self.source()), 5)
        self.put('page.md', '---\n- not a mapping\n---\n')
        self.assertEqual(self.source()[0][1], 'frontmatter')

    def test_entire_body_is_covered(self):
        findings = self.built('<head><title>Ignore head title sentence.</title></head><body><header>These are sentences.</header><main></main><dialog><h2>Chat</h2></dialog><footer>one two three four five six</footer></body>')
        self.assertEqual(len(findings), 3)

    def test_addresses_and_evidence(self):
        self.put('page.md', '---\ntitle: My title\ncopy:\n  group:\n    key: Some display text\n---\nBody.\n')
        self.assertEqual(self.built('<body><h1 data-md="page.md" data-md-key="title">My title</h1><div data-md="page.md">These are sentences.</div><p data-evidence="recorded">These are sentences.</p></body>'), [])
        for attrs in ['data-md="../page.md"', 'data-md="/page.md"', 'data-md="missing.md"',
                      'data-md-key="title"', 'data-md="page.md" data-md-key="missing"',
                      'data-md="page.md" data-md-key="copy"']:
            self.assertTrue(any(row[1] == 'address' for row in self.built(f'<body><p {attrs}>Words.</p></body>')), attrs)
        self.assertEqual(self.built('<body><p data-md="page.md" data-md-key="copy.group.key">Some display text</p></body>'), [])
        self.assertTrue(self.built('<body><p data-md="page.md" data-md-key="title">Wrong value</p></body>'))
        self.assertTrue(self.built('<body><main data-md="page.md">Words.</main></body>'))

    def test_reader_attributes_and_void_elements(self):
        findings = self.built('<body><img alt="These are sentences."><p>These are other sentences.</p></body>')
        self.assertEqual(len(findings), 2)

    def test_empty_build_is_an_error(self):
        with self.assertRaises(ValueError):
            rule.scan_built(self.root, self.root / '_site', RULES)

    def test_ratchet_new_stale_duplicate_and_growth(self):
        rows = [('a.html', 'prose', 'These are sentences.')]
        current = rule.identities('source', rows)
        self.assertEqual(rule.ratchet(current, current, 'source'), (set(), set(), set()))
        self.assertEqual(rule.ratchet(current, set(), 'source')[0], current)
        self.assertEqual(rule.ratchet(set(), current, 'source')[1], current)
        doubled = rule.identities('source', rows * 2)
        self.assertEqual(len(rule.ratchet(doubled, current, 'source')[0]), 1)
        self.assertEqual(rule.ratchet(current, current, 'source', set())[2], current)
        built = rule.identities('built', rows)
        self.assertFalse(rule.ratchet(current, current | built, 'source')[1])
        with self.assertRaises(ValueError):
            rule.read_debt('\n'.join(list(current) * 2))

    def test_lesson_prompt_required_phrases(self):
        path = 'courses/ai-theology/session-3/index.md'
        phrases = RULES['copy_contracts'][path]['copy.lesson_prompt.assistant']['required']
        for missing in phrases:
            prompt = '. '.join(p for p in phrases if p != missing)
            self.put(path, '---\n' + yaml.safe_dump({'copy': {'lesson_prompt': {'assistant': prompt}}}) + '---\n')
            self.assertTrue(any(row[1] == 'copy-contract' for row in self.source()), missing)

    def test_exception_contract(self):
        root = Path(__file__).resolve().parent.parent
        for exception in RULES['exceptions'] + RULES['key_rule_exceptions'] + [RULES['archive_envelope']]:
            self.assertTrue(exception['reason'])
            self.assertTrue(exception.get('capture_id') or exception.get('test'))
            if exception.get('test'):
                self.assertTrue((root / exception['test'].split(':')[0]).is_file())
        # A changed capture cannot disappear behind the exception.
        path = RULES['exceptions'][0]['path']
        self.put(path, '{"capture_id": "changed"}')
        self.assertEqual(self.source()[0][1], 'capture')
        import json
        self.put(path, json.dumps({'capture_id': RULES['exceptions'][0]['capture_id'], 'text': 'Changed prose.'}))
        self.assertEqual(self.source()[0][1], 'capture')


if __name__ == '__main__':
    unittest.main()
