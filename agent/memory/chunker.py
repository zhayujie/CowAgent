"""
Text chunking utilities for memory

Splits text into chunks with token limits and overlap
"""

from __future__ import annotations
from typing import List
from dataclasses import dataclass


def _split_lines(text: str) -> list:
    """Split into lines, dropping the empty element after a trailing newline.

    Without this a file ending in "\n" is numbered one line too long, so
    memory_search reports a phantom line past the end. Matches memory_get and
    the read tool.
    """
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    return lines


@dataclass
class TextChunk:
    """Represents a text chunk with line numbers"""
    text: str
    start_line: int
    end_line: int
    # Ordinal of a hard-split piece of one over-long line; 0 for ordinary chunks.
    part: int = 0


class TextChunker:
    """Chunks text by line count with token estimation"""
    
    def __init__(self, max_tokens: int = 500, overlap_tokens: int = 50):
        """
        Initialize chunker
        
        Args:
            max_tokens: Maximum tokens per chunk
            overlap_tokens: Overlap tokens between chunks
        """
        self.max_tokens = max_tokens
        self.overlap_tokens = overlap_tokens
        # Rough estimation: ~4 chars per token for English/Chinese mixed
        self.chars_per_token = 4
    
    def chunk_text(self, text: str) -> List[TextChunk]:
        """
        Chunk text into overlapping segments
        
        Args:
            text: Input text to chunk
            
        Returns:
            List of TextChunk objects
        """
        if not text.strip():
            return []
        
        lines = _split_lines(text)
        chunks = []
        
        max_chars = self.max_tokens * self.chars_per_token
        overlap_chars = self.overlap_tokens * self.chars_per_token
        
        current_chunk = []
        current_chars = 0
        start_line = 1
        
        for i, line in enumerate(lines, start=1):
            line_chars = len(line)
            
            # If single line exceeds max, split it
            if line_chars > max_chars:
                # Save current chunk if exists
                if current_chunk:
                    chunks.append(TextChunk(
                        text='\n'.join(current_chunk),
                        start_line=start_line,
                        end_line=i - 1
                    ))
                    current_chunk = []
                    current_chars = 0
                
                # Split long line into multiple chunks
                for part, sub_chunk in enumerate(self._split_long_line(line, max_chars)):
                    chunks.append(TextChunk(
                        text=sub_chunk,
                        start_line=i,
                        end_line=i,
                        part=part
                    ))
                
                start_line = i + 1
                continue
            
            # Check if adding this line would exceed limit
            separator_chars = 1 if current_chunk else 0
            if current_chars + separator_chars + line_chars > max_chars and current_chunk:
                # Save current chunk
                chunks.append(TextChunk(
                    text='\n'.join(current_chunk),
                    start_line=start_line,
                    end_line=i - 1
                ))
                
                # Start new chunk with overlap
                # Leave room for the incoming line and its separator.
                overlap_budget = min(overlap_chars, max_chars - line_chars - 1)
                overlap_lines = self._get_overlap_lines(current_chunk, overlap_budget)
                current_chunk = overlap_lines + [line]
                current_chars = sum(len(l) for l in current_chunk) + len(current_chunk) - 1
                start_line = i - len(overlap_lines)
            else:
                # Add line to current chunk
                current_chunk.append(line)
                current_chars += separator_chars + line_chars
        
        # Save last chunk
        if current_chunk:
            chunks.append(TextChunk(
                text='\n'.join(current_chunk),
                start_line=start_line,
                end_line=len(lines)
            ))
        
        # A blank line sitting next to an over-long line is flushed as its own
        # chunk whose text is empty. Such chunks carry nothing, and embedding
        # APIs reject an empty string inside a batch by failing the whole
        # request, so they must not reach the index.
        return [c for c in chunks if c.text.strip()]
    
    def _split_long_line(self, line: str, max_chars: int) -> List[str]:
        """Split a single long line into multiple chunks"""
        chunks = []
        for i in range(0, len(line), max_chars):
            chunks.append(line[i:i + max_chars])
        return chunks
    
    def _get_overlap_lines(self, lines: List[str], target_chars: int) -> List[str]:
        """Get last few lines that fit within target_chars for overlap"""
        overlap = []
        chars = 0
        
        for line in reversed(lines):
            line_chars = len(line) + (1 if overlap else 0)
            if chars + line_chars > target_chars:
                break
            overlap.insert(0, line)
            chars += line_chars
        
        return overlap
    
    # --- Markdown structure-aware chunking ---------------------------------
    # Fixed char thresholds (independent of the token-based params above).
    # Calibrated by eval: single-file boundary, title-aware split only when a
    # file exceeds the target, cross-heading greedy merge + single tail fold.
    MD_CHUNK_TARGET = 1500   # char soft ceiling per chunk
    MD_FRAGMENT_MAX = 400    # a trailing block <= this folds into the previous

    # Bump whenever chunk_markdown()'s strategy changes in a way that alters
    # existing chunk boundaries. Used to tell an already-built index apart from
    # one produced by the current algorithm (see detect_chunker_version), so
    # /memory status can suggest a rebuild instead of silently keeping stale
    # boundaries forever (file hashes do not change when only the chunker does).
    # v2: keep text before the first heading; end a heading's body at the next
    # heading of any level (skipped levels used to be indexed twice).
    # v3: hard-split pieces of one over-long line carry a part ordinal in their id.
    # v4: a heading section longer than the chunk_text budget is split further.
    CHUNKER_VERSION = 4

    def chunk_markdown(self, text: str) -> List[TextChunk]:
        """Chunk a markdown file while respecting its heading structure.

        Strategy (per file):
          - A file <= MD_CHUNK_TARGET chars is ONE chunk (whole file is a
            strong semantic unit; most real memory files take this path).
          - Larger files are heading-aware split via markdown-it:
              * candidate segment = every heading node's OWN direct body only
                (heading line up to its first direct child heading); parent
                headings do NOT swallow child bodies;
              * a segment longer than the chunk_text budget is split by
                chunk_text, which keeps each piece within its budget;
              * cross-heading greedy merge: walk segments in order, a segment
                joins the current block iff the total stays <= MD_CHUNK_TARGET,
                else it starts a new block;
              * single tail fold: if the last block is <= MD_FRAGMENT_MAX chars
                it is folded into the previous block unconditionally.
        Line numbers are 1-based over the whole file, matching chunk_text.

        Args:
            text: full markdown file content

        Returns:
            List of TextChunk objects
        """
        if not text.strip():
            return []
        lines = _split_lines(text)

        # Whole file under target: single chunk (semantic isolation).
        if len(text) <= self.MD_CHUNK_TARGET:
            return [TextChunk(text=text, start_line=1, end_line=len(lines))]

        # Delay import so the zero-dep chunk_text path and module import are
        # unaffected when markdown-it is unavailable.
        try:
            import markdown_it
        except ImportError:
            # Fallback: no parser -> plain line splitter.
            return self.chunk_text(text)

        segments = self._md_leaf_segments(text, lines, markdown_it)
        if not segments:
            return [TextChunk(text=text, start_line=1, end_line=len(lines))]
        segments = self._split_long_segments(segments)

        # Greedy cross-heading merge.
        blocks: List[List[dict]] = [[segments[0]]]
        cur_len = len(segments[0]['text'])
        for seg in segments[1:]:
            if cur_len + len(seg['text']) <= self.MD_CHUNK_TARGET:
                blocks[-1].append(seg)
                cur_len += len(seg['text'])
            else:
                blocks.append([seg])
                cur_len = len(seg['text'])

        # Single tail fold: if the last block is a fragment (<= MD_FRAGMENT_MAX
        # chars), fold it unconditionally into the previous block.
        if len(blocks) >= 2:
            tail_len = sum(len(s['text']) for s in blocks[-1])
            if tail_len <= self.MD_FRAGMENT_MAX:
                tail = blocks.pop()
                blocks[-1].extend(tail)

        result: List[TextChunk] = []
        for blk in blocks:
            # Join consecutive pieces of one hard-split line directly so tail
            # folding does not split a word; dropped whitespace-only pieces must
            # still keep the paragraph separator.
            parts = [blk[0]['text']]
            for prev, seg in zip(blk, blk[1:]):
                same_line_cont = (
                    seg.get('part', 0) == prev.get('part', 0) + 1
                    and prev['start_line'] == seg['start_line']
                    and prev['end_line'] == seg['end_line']
                )
                if not same_line_cont:
                    parts.append('\n\n')
                parts.append(seg['text'])
            content = ''.join(parts)
            start_line = blk[0]['start_line']           # already 1-based
            end_line = blk[-1]['end_line']               # already 1-based
            result.append(TextChunk(text=content, start_line=start_line, end_line=end_line,
                                    part=blk[0].get('part', 0)))
        return result

    def _split_long_segments(self, segments: List[dict]) -> List[dict]:
        """Split a segment longer than the chunk_text budget with chunk_text.

        A heading's body (or a file with no headings) has no size limit, so a
        long section would become one chunk far beyond what embedding APIs
        accept per input. One rejected input fails the whole batched embed in
        sync(), so no changed file gets indexed until the section is shortened.
        """
        max_chars = self.max_tokens * self.chars_per_token
        result = []
        for seg in segments:
            if len(seg['text']) <= max_chars:
                result.append(seg)
                continue
            offset = seg['start_line'] - 1
            for piece in self.chunk_text(seg['text']):
                result.append({'start_line': piece.start_line + offset,
                               'end_line': piece.end_line + offset,
                               'text': piece.text, 'part': piece.part})
        return result

    def _md_leaf_segments(self, text: str, lines: List[str], markdown_it) -> List[dict]:
        """Return every heading's OWN direct body as a candidate segment.

        A segment is the heading line plus its text up to the next heading of
        any level, so parent headings do NOT swallow child bodies. Text before
        the first heading is a segment of its own. 1-based line numbers; dicts
        carry {'start_line','end_line','text'}.
        """
        md = markdown_it.MarkdownIt()
        toks = md.parse(text)

        heads = []
        for i, t in enumerate(toks):
            if t.type == 'heading_open' and i + 1 < len(toks) and toks[i + 1].type == 'inline':
                heads.append({'line': t.map[0], 'level': int(t.tag[1])})  # 0-based line

        if not heads:
            return [{'start_line': 1, 'end_line': len(lines), 'text': text}]

        n = len(heads)
        segs = []
        # Text before the first heading (a preface, a note, a TOC) belongs to
        # no heading, so it gets a segment of its own instead of being dropped.
        first0 = heads[0]['line']
        preface = '\n'.join(lines[:first0]).rstrip()
        if preface.strip():
            segs.append({'start_line': 1, 'end_line': first0, 'text': preface})
        for i, h in enumerate(heads):
            start0 = h['line']
            # A heading's own body stops at the next heading of ANY level: a
            # deeper one is a child (even when levels are skipped, e.g. # then
            # ###), a shallower or equal one closes the section.
            end0 = heads[i + 1]['line'] if i + 1 < n else len(lines)  # exclusive 0-based
            # Convert to 1-based inclusive lines.
            start_line = start0 + 1
            end_line = end0  # end0 is 0-based exclusive -> 1-based inclusive end
            content = '\n'.join(lines[start0:end0]).rstrip()
            if content.strip():
                segs.append({'start_line': start_line, 'end_line': end_line,
                             'text': content})
        return segs

