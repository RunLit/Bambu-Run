// Shows the Markdown that AI services write. It only ever makes the elements below, and never reads HTML, so an answer
// can't bring a script. Images are left out on purpose: their address could carry data to somebody else.
window.bambuMarkdown = (() => {
    const INLINE = /`([^`]+)`|\*\*(.+?)\*\*|__(.+?)__|\*([^*\s][^*]*)\*|\[([^\]]+)\]\(([^)\s]+)\)/;
    const ITEM = /^(\s*)(?:[-*+]|(\d+)[.)])\s+(.*)$/;
    const DIVIDER = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

    const make = (tag, className, ...children) => {
        const element = document.createElement(tag);
        if (className) element.className = className;
        element.append(...children);
        return element;
    };

    /** Only web addresses and pages of this site: never javascript: or data: */
    const isSafe = url => /^https?:\/\//i.test(url) || /^\/(?![/\\])/.test(url);

    const link = (text, url) => {
        const element = make('a', '', ...inline(text));
        element.href = url;
        element.title = url;
        if (!url.startsWith('/')) { element.target = '_blank'; element.rel = 'noopener noreferrer'; }
        return element;
    };

    /** A filament color, as a spool */
    const spool = color => {
        const element = make('span', 'chat-spool');
        element.style.setProperty('--spool', color);
        element.title = color;
        return element;
    };

    const inline = text => {
        const parts = [];
        while (text) {
            const found = INLINE.exec(text);
            if (!found) { parts.push(text); break; }
            if (found.index) parts.push(text.slice(0, found.index));
            const [whole, code, bold, bold2, italic, label, url] = found;
            if (code) parts.push(/^#[0-9a-f]{6}$/i.test(code) ? spool(code) : make('code', '', code));
            else if (bold || bold2) parts.push(make('strong', '', ...inline(bold || bold2)));
            else if (italic) parts.push(make('em', '', ...inline(italic)));
            else parts.push(...(isSafe(url) ? [link(label, url)] : [label]));
            text = text.slice(found.index + whole.length);
        }
        return parts;
    };

    const cells = line => line.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(cell => cell.trim().replaceAll('\\|', '|'));

    const table = (head, rows) => {
        const row = (line, tag) => make('tr', '', ...cells(line).map(cell => make(tag, '', ...inline(cell))));
        return make('div', 'table-responsive', make('table', 'table table-sm',
            make('thead', '', row(head, 'th')), make('tbody', '', ...rows.map(line => row(line, 'td')))));
    };

    /** Takes the items off the front of lines, with deeper ones as lists inside. */
    const list = lines => {
        const [, indent, number] = ITEM.exec(lines[0]);
        const element = make(number ? 'ol' : 'ul');
        if (number) element.start = Number(number);
        while (lines.length) {
            const item = ITEM.exec(lines[0]);
            if (item && item[1].length < indent.length) break;
            if (item && item[1].length > indent.length && element.lastChild) element.lastChild.append(list(lines));
            else if (item) { element.append(make('li', '', ...inline(item[3]))); lines.shift(); }
            else if (/^\s+\S/.test(lines[0])) element.lastChild.append(' ', ...inline(lines.shift().trim()));
            else break;
        }
        return element;
    };

    const block = lines => {
        const line = lines[0];
        if (line.startsWith('```')) {
            lines.shift();
            const end = lines.findIndex(other => other.startsWith('```'));
            const code = lines.splice(0, end < 0 ? lines.length : end);
            lines.shift();
            return make('pre', '', make('code', '', code.join('\n')));
        }
        const heading = /^(#{1,6})\s+(.*)$/.exec(line);
        if (heading) { lines.shift(); return make(`h${Math.min(heading[1].length + 1, 4)}`, '', ...inline(heading[2])); }
        if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { lines.shift(); return make('hr'); }
        if (line.includes('|') && lines.length > 1 && DIVIDER.test(lines[1])) {
            const head = lines.splice(0, 2)[0];
            const end = lines.findIndex(other => !other.includes('|'));
            return table(head, lines.splice(0, end < 0 ? lines.length : end));
        }
        if (ITEM.test(line)) return list(lines);
        if (line.startsWith('>')) {
            const end = lines.findIndex(other => !other.startsWith('>'));
            const quoted = lines.splice(0, end < 0 ? lines.length : end).map(other => other.replace(/^>\s?/, ''));
            return make('blockquote', 'border-start ps-3', render(quoted.join('\n')));
        }
        const paragraph = make('p');
        do paragraph.append(...inline(lines.shift()), '\n');
        while (lines.length && lines[0].trim() && !/^(```|#{1,6}\s|>)/.test(lines[0]) && !ITEM.test(lines[0]));
        return paragraph;
    };

    const render = text => {
        const fragment = document.createDocumentFragment();
        const lines = text.split('\n');
        while (lines.length) {
            if (lines[0].trim()) fragment.append(block(lines));
            else lines.shift();
        }
        return fragment;
    };

    return { render, make, isSafe };
})();
