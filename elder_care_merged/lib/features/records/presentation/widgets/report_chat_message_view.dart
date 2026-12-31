import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Parsed reading point extracted strictly from the assistant's verified reply.
class ParsedReadingPoint {
  final String label;
  final double? value;
  final String? date;
  final bool unavailable;

  const ParsedReadingPoint({
    required this.label,
    required this.value,
    this.date,
    this.unavailable = false,
  });

  bool get hasValue => !unavailable && value != null;
}

final _criticalStatusRe = RegExp(
  r'\b(critical|very\s+high|very\s+low)\b',
  caseSensitive: false,
);
final _negatedCriticalRe = RegExp(
  r'\b(?:not|no|never|without|non[-\s]+)\s*(?:a\s+|in\s+a\s+)?(?:critical|very\s+high|very\s+low)\b',
  caseSensitive: false,
);

/// Returns true strictly when an explicit backend status/note marks a reading
/// as critical, very high, or very low (with negation guards). Never infers
/// criticality from raw numeric values or plain "high"/"low" labels.
bool isExplicitCriticalStatus(String? raw) {
  if (raw == null || raw.trim().isEmpty) return false;
  final text = raw.trim();
  if (_negatedCriticalRe.hasMatch(text)) return false;
  return _criticalStatusRe.hasMatch(text);
}

/// Parsed metric bullet (e.g., trend chain, Report N trend, or reading row).
class ParsedMetricItem {
  final String name;
  final String description;
  final List<ParsedReadingPoint> readings;
  final String? unit;
  final String? status;
  final String? targetText;
  final double? targetValue;
  final bool isRatio;
  final String? trailingNote;

  const ParsedMetricItem({
    required this.name,
    required this.description,
    this.readings = const [],
    this.unit,
    this.status,
    this.targetText,
    this.targetValue,
    this.isRatio = false,
    this.trailingNote,
  });

  bool get isCritical =>
      isExplicitCriticalStatus(status) ||
      isExplicitCriticalStatus(trailingNote);

  ParsedReadingPoint? get latest {
    for (var i = readings.length - 1; i >= 0; i--) {
      if (readings[i].hasValue) return readings[i];
    }
    return null;
  }

  List<ParsedReadingPoint> get numericReadings =>
      readings.where((r) => r.hasValue).toList(growable: false);

  bool get hasChart => numericReadings.length >= 2;
}

/// Single-date reading row for snapshot grid cards (e.g., Reported readings for Oct 24, 2026).
class ParsedSnapshotReading {
  final String name;
  final String valueText;
  final String? unit;
  final String? referenceText;
  final String? statusText;
  final String? statusEmoji;
  final bool isRatio;
  final String? date;

  const ParsedSnapshotReading({
    required this.name,
    required this.valueText,
    this.unit,
    this.referenceText,
    this.statusText,
    this.statusEmoji,
    this.isRatio = false,
    this.date,
  });

  bool get isCritical =>
      isExplicitCriticalStatus(statusText) ||
      isExplicitCriticalStatus(referenceText);
}

/// Two-report or multi-report comparison item (e.g., went up from 224 to 242 mg/dL).
class ParsedComparisonItem {
  final String name;
  final String direction; // 'up' | 'down' | 'same'
  final double? fromValue;
  final double toValue;
  final String? unit;
  final String? deltaLabel;
  final String? patternNote;
  final bool isRatio;
  final String? fromDate;
  final String? toDate;

  const ParsedComparisonItem({
    required this.name,
    required this.direction,
    required this.fromValue,
    required this.toValue,
    this.unit,
    this.deltaLabel,
    this.patternNote,
    this.isRatio = false,
    this.fromDate,
    this.toDate,
  });

  bool get isCritical => isExplicitCriticalStatus(patternNote);
}

/// Structured view of an assistant message. Falls back gracefully to rich
/// formatted prose for short or free-form answers.
class ParsedReportReply {
  final List<String> introParagraphs;
  final List<ParsedMetricItem> metrics;
  final List<ParsedSnapshotReading> snapshotReadings;
  final List<ParsedComparisonItem> comparisons;
  final List<String> plainBullets;
  final List<String> closingNotes;
  final bool isSyntheticNotice;

  const ParsedReportReply({
    this.introParagraphs = const [],
    this.metrics = const [],
    this.snapshotReadings = const [],
    this.comparisons = const [],
    this.plainBullets = const [],
    this.closingNotes = const [],
    this.isSyntheticNotice = false,
  });

  bool get hasStructuredMetrics => metrics.isNotEmpty;
  bool get hasTrendCharts => metrics.any((m) => m.hasChart);
  bool get hasSnapshotGrid => snapshotReadings.length >= 3;
  bool get hasComparisons => comparisons.isNotEmpty;
}

final _bulletLineRe = RegExp(r'^[-•*]\s+(.*)$');
final _boldLeadRe = RegExp(r'^\*\*([^*]+?)\*\*\s*(.*)$');
final _boldMetricRe = RegExp(r'^\*\*([^*:]+?):?\*\*:?\s*(.*)$');
final _leadingEmojiRe = RegExp(r'^([\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]+)\s*', unicode: true);
final _unitRe = RegExp(
  r'\b(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg)\b',
  caseSensitive: false,
);
final _statusRe = RegExp(
  r'(?:classified|latest is|status is|marked as|is now)\s*[“”"]?([A-Za-z][A-Za-z \-]{2,24}?)[“”"]?(?:[.,;]|$)',
  caseSensitive: false,
);
final _targetRe = RegExp(
  r'(?:range|limit|desirable|target|normal)\s+is\s+([<>≤≥]=?\s*\d+(?:\.\d+)?(?:\s*[A-Za-z/%µ]+)?)',
  caseSensitive: false,
);
final _numberOnlyRe = RegExp(r'(\d+(?:\.\d+)?)');
final _dateInParensRe = RegExp(r'(\d{4}-\d{2}-\d{2})');
final _reportValPattern = RegExp(
  r'(\d+(?:\.\d+)?)\s*(?:mg/dL|mmol/L|g/dL|%|U/L|IU/L)?\s*in\s*Report\s*(\d+)(?:\s*\((?:both\s*)?(\d{4}-\d{2}-\d{2})\))?',
  caseSensitive: false,
);
final _rangeLeadRe = RegExp(
  r'((?:\d+(?:\.\d+)?(?:\s*,\s*and\s+|\s*,\s*|\s+and\s+))+\d+(?:\.\d+)?)\s*(?:mg/dL|mmol/L|g/dL|%|U/L|IU/L)?\s*in\s*Reports?\s*(\d+)\s*[–\-—to]+\s*(\d+)',
  caseSensitive: false,
);
final _thenReportRe = RegExp(
  r'then\s+(\d+(?:\.\d+)?)\s*(?:mg/dL|mmol/L|g/dL|%|U/L|IU/L)?\s*in\s*Report\s*(\d+)(?:\s*\((\d{4}-\d{2}-\d{2})\))?',
  caseSensitive: false,
);
final _arrowSplitRe = RegExp(r'\s*(?:→|->)\s*');
final _datedArrowPointRe = RegExp(
  r'^([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})\s*[—–\-:]\s*(unavailable|\d+(?:\.\d+)?)(?:\s*(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg))?(.*)$',
  caseSensitive: false,
);
final _unitPrefixRe = RegExp(
  r'^\((mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg)\)\s*',
  caseSensitive: false,
);
final _snapshotDashRe = RegExp(
  r'^[—–\-:]\s*(unavailable|\d+(?:\.\d+)?)(?:\s*(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg))?(?:\s*\(([^)]+)\))?\.?$',
  caseSensitive: false,
);
final _cmpMoveRe = RegExp(
  r'^went\s+(up|down)\s+from\s+(\d+(?:\.\d+)?)\s+to\s+(\d+(?:\.\d+)?)(?:\s*(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg))?(?:\s*\(([^)]+)\))?\.?$',
  caseSensitive: false,
);
final _cmpSameRe = RegExp(
  r'^stayed(?:\s+the\s+same)?\s+at\s+(\d+(?:\.\d+)?)(?:\s*(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg))?(?:\s*\(([^)]+)\))?\.?$',
  caseSensitive: false,
);
final _sharedUnitNoteRe = RegExp(
  r'(?:all\s+)?values\s+are\s+in\s+(mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg)',
  caseSensitive: false,
);
final _unboldedCmpRe = RegExp(
  r'^([A-Za-z][A-Za-z0-9 /\-()]{1,44}?):?\s+(went\s+(?:up|down)\s+from\s+\d+(?:\.\d+)?\s+to\s+\d+(?:\.\d+)?.*|stayed(?:\s+the\s+same)?\s+at\s+\d+(?:\.\d+)?.*)$',
  caseSensitive: false,
);
final _unboldedSnapRe = RegExp(
  r'^([A-Za-z][A-Za-z0-9 /\-()]{1,42}?)\s*(?:[:—–]|\s+is\s+|\s+was\s+)\s*((?:unavailable|\d+(?:\.\d+)?)(?:\s*(?:mg/dL|mmol/L|g/dL|U/L|IU/L|mIU/L|ng/mL|pg/mL|µg/dL|ug/dL|%|bpm|mmHg))?(?:\s*\([^)]+\))?\.?)$',
  caseSensitive: false,
);
final _proseLeadStopRe = RegExp(
  r'^(?:ask|talk|try|avoid|eat|drink|walk|please|call|if|when|you|your|these|values|ratios|note|remember|check|discuss|keep|limit|reduce|increase|skip|stay|this|that|it|he|she|they|for|and|but|or|so|however|also|one|some|overall)\b',
  caseSensitive: false,
);
final _evidencePathRe = RegExp(r'^/facts/([^/]+)/(\d{4}-\d{2}-\d{2})$');

const _knownMetricMeta = <String, ({String label, String? unit, bool isRatio})>{
  'total_cholesterol': (label: 'Total Cholesterol', unit: 'mg/dL', isRatio: false),
  'ldl_cholesterol': (label: 'LDL Cholesterol', unit: 'mg/dL', isRatio: false),
  'hdl_cholesterol': (label: 'HDL Cholesterol', unit: 'mg/dL', isRatio: false),
  'triglycerides': (label: 'Triglycerides', unit: 'mg/dL', isRatio: false),
  'non_hdl_cholesterol': (label: 'Non-HDL Cholesterol', unit: 'mg/dL', isRatio: false),
  'total_cholesterol_hdl_ratio': (label: 'TC/HDL Ratio', unit: null, isRatio: true),
  'ldl_hdl_ratio': (label: 'LDL/HDL Ratio', unit: null, isRatio: true),
};

String _humanizeParamId(String id) {
  final known = _knownMetricMeta[id];
  if (known != null) return known.label;
  return id
      .split('_')
      .where((w) => w.isNotEmpty)
      .map((w) => '${w[0].toUpperCase()}${w.substring(1)}')
      .join(' ');
}

String _normalizeMetricKey(String name) {
  final low = name.trim().toLowerCase().replaceAll(RegExp(r'[^a-z0-9/]+'), ' ').trim();
  if (low == 'ldl' || low.startsWith('ldl cholesterol') || low.contains('bad cholesterol')) {
    return 'ldl_cholesterol';
  }
  if (low == 'hdl' || low.startsWith('hdl cholesterol') || low.contains('good cholesterol')) {
    return 'hdl_cholesterol';
  }
  if (low == 'total cholesterol' || low == 'tc') return 'total_cholesterol';
  if (low.startsWith('non hdl')) return 'non_hdl_cholesterol';
  if (low.startsWith('triglyceride')) return 'triglycerides';
  if (low.contains('total cholesterol/hdl') || low.contains('tc/hdl')) {
    return 'total_cholesterol_hdl_ratio';
  }
  if (low.contains('ldl/hdl')) return 'ldl_hdl_ratio';
  return low;
}

String _prettyIsoDate(String iso) {
  final dt = DateTime.tryParse(iso.trim());
  if (dt == null) return iso;
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  return '${months[dt.month - 1]} ${dt.day}, ${dt.year}';
}

({String name, String rest})? _splitBulletMetric(String content) {
  final boldLead = _boldLeadRe.firstMatch(content);
  if (boldLead != null) {
    return (
      name: boldLead.group(1)!.trim().replaceAll(RegExp(r':$'), ''),
      rest: boldLead.group(2)!.trim(),
    );
  }
  final cmpLead = _unboldedCmpRe.firstMatch(content);
  if (cmpLead != null) {
    final name = cmpLead.group(1)!.trim().replaceAll(RegExp(r':$'), '');
    if (!_proseLeadStopRe.hasMatch(name)) {
      return (name: name, rest: cmpLead.group(2)!.trim());
    }
  }
  final snapLead = _unboldedSnapRe.firstMatch(content);
  if (snapLead != null) {
    final name = snapLead.group(1)!.trim().replaceAll(RegExp(r':$'), '');
    if (!_proseLeadStopRe.hasMatch(name) && !name.contains('.')) {
      return (name: name, rest: '— ${snapLead.group(2)!.trim()}');
    }
  }
  return null;
}

/// Groups structured backend `evidence` rows (`/facts/{param}/{date}`) into
/// chronologically ordered series per parameter.
Map<String, List<ParsedReadingPoint>> parseEvidenceSeries(
  List<dynamic> evidence,
) {
  final byParam = <String, Map<String, double>>{};
  for (final raw in evidence) {
    if (raw is! Map) continue;
    final path = raw['path']?.toString() ?? '';
    final valueObj = raw['value'];
    String? param;
    String? isoDate;
    double? numVal;
    if (valueObj is Map) {
      param = valueObj['parameter']?.toString();
      isoDate = valueObj['date']?.toString();
      final rawNum = valueObj['value'];
      if (rawNum is num) {
        numVal = rawNum.toDouble();
      } else if (rawNum is String) {
        numVal = double.tryParse(rawNum);
      }
    }
    final pm = _evidencePathRe.firstMatch(path);
    if (pm != null) {
      param ??= pm.group(1);
      isoDate ??= pm.group(2);
    }
    if (param == null || isoDate == null || numVal == null) continue;
    byParam.putIfAbsent(param, () => <String, double>{})[isoDate] = numVal;
  }
  final out = <String, List<ParsedReadingPoint>>{};
  for (final entry in byParam.entries) {
    final dates = entry.value.keys.toList()..sort();
    out[entry.key] = [
      for (final d in dates)
        ParsedReadingPoint(
          label: _shortenAxisDate(d),
          value: entry.value[d],
          date: _prettyIsoDate(d),
        ),
    ];
  }
  return out;
}

bool _isRatioName(String name) =>
    name.toLowerCase().contains('ratio') || name.toLowerCase().contains('/hdl');

/// Parses a dated arrow chain such as:
/// `(mg/dL) Jun 24, 2026 — 232 → Jul 24, 2026 — 221 → ...`
({List<ParsedReadingPoint> points, String? unit, String? trailingNote})?
parseArrowTrendChain(String description) {
  var body = description.trim();
  String? unit;
  final unitPrefix = _unitPrefixRe.firstMatch(body);
  if (unitPrefix != null) {
    unit = unitPrefix.group(1);
    body = body.substring(unitPrefix.end).trim();
  }
  if (!body.contains('→') && !body.contains('->')) return null;

  final parts = body.split(_arrowSplitRe);
  if (parts.length < 2) return null;

  final points = <ParsedReadingPoint>[];
  String? trailingNote;
  for (var i = 0; i < parts.length; i++) {
    final part = parts[i].trim();
    final match = _datedArrowPointRe.firstMatch(part);
    if (match == null) return null;
    final rawDate = match.group(1)!.trim();
    final rawVal = match.group(2)!.trim().toLowerCase();
    final inlineUnit = match.group(3);
    final tail = match.group(4)?.trim() ?? '';
    unit ??= inlineUnit;
    if (tail.isNotEmpty) {
      if (i == parts.length - 1) {
        trailingNote = tail.replaceFirst(RegExp(r'^[.,;\s]+'), '').trim();
        if (trailingNote.isEmpty) trailingNote = null;
      } else {
        return null;
      }
    }
    final isUnavailable = rawVal == 'unavailable';
    points.add(
      ParsedReadingPoint(
        label: _shortenAxisDate(rawDate),
        value: isUnavailable ? null : double.tryParse(rawVal),
        date: rawDate,
        unavailable: isUnavailable,
      ),
    );
  }
  if (points.where((p) => p.hasValue).length < 2) return null;
  return (points: points, unit: unit, trailingNote: trailingNote);
}

String _shortenAxisDate(String rawDate) {
  // "Jun 24, 2026" -> "Jun 24"; "2026-10-24" -> "Oct 24"
  final mdy = RegExp(r'^([A-Za-z]{3})[A-Za-z]*\s+(\d{1,2}),?\s+\d{4}$')
      .firstMatch(rawDate.trim());
  if (mdy != null) return '${mdy.group(1)} ${mdy.group(2)}';
  final iso = DateTime.tryParse(rawDate.trim());
  if (iso != null) {
    const months = [
      'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
    ];
    return '${months[iso.month - 1]} ${iso.day}';
  }
  return rawDate.trim();
}

/// Parses strictly factual text emitted by the backend into structured cards.
/// Never invents or modifies numbers, units, dates, or classifications.
ParsedReportReply parseReportReply(String rawText) {
  final lines = rawText.replaceAll('\r\n', '\n').split('\n');
  final intro = <String>[];
  final metrics = <ParsedMetricItem>[];
  final snapshotReadings = <ParsedSnapshotReading>[];
  final comparisons = <ParsedComparisonItem>[];
  final plainBullets = <String>[];
  final closing = <String>[];
  var seenBullet = false;

  final sharedUnitMatch = _sharedUnitNoteRe.firstMatch(rawText);
  final sharedUnit = sharedUnitMatch?.group(1);

  for (final rawLine in lines) {
    final line = rawLine.trim();
    if (line.isEmpty) continue;

    final bulletMatch = _bulletLineRe.firstMatch(line);
    if (bulletMatch != null) {
      seenBullet = true;
      var content = bulletMatch.group(1)!.trim();
      String? emoji;
      final emojiMatch = _leadingEmojiRe.firstMatch(content);
      if (emojiMatch != null) {
        emoji = emojiMatch.group(1);
        content = content.substring(emojiMatch.end).trim();
      }

      // Pattern 1: Bolded OR unbolded arrow trend, comparison, or snapshot bullet
      final lead = _splitBulletMetric(content);
      if (lead != null) {
        final rawName = lead.name;
        final rest = lead.rest;

        final arrow = parseArrowTrendChain(rest);
        if (arrow != null) {
          final isRatio = _isRatioName(rawName) || arrow.unit == null;
          metrics.add(
            ParsedMetricItem(
              name: rawName,
              description: rest,
              readings: arrow.points,
              unit: isRatio ? null : arrow.unit,
              isRatio: isRatio,
              trailingNote: arrow.trailingNote,
            ),
          );
          continue;
        }

        // Pattern 2: Comparison bullet ("went up/down from X to Y", "stayed at X")
        final cmpText = rest.replaceFirst(RegExp(r'^[:—–]\s*'), '').trim();
        final move = _cmpMoveRe.firstMatch(cmpText);
        if (move != null) {
          final fromV = double.tryParse(move.group(2)!);
          final toV = double.tryParse(move.group(3)!);
          if (fromV != null && toV != null) {
            final isRatio = _isRatioName(rawName);
            final unit = isRatio ? null : (move.group(4) ?? sharedUnit);
            final diff = toV - fromV;
            final sign = diff > 0 ? '+' : '−';
            final magStr = _formatCompactValue(diff.abs());
            final unitSuffix = unit == null ? '' : ' $unit';
            comparisons.add(
              ParsedComparisonItem(
                name: rawName,
                direction: move.group(1)!.toLowerCase(),
                fromValue: fromV,
                toValue: toV,
                unit: unit,
                deltaLabel: '$sign$magStr$unitSuffix',
                patternNote: move.group(5)?.trim(),
                isRatio: isRatio,
              ),
            );
            continue;
          }
        }
        final same = _cmpSameRe.firstMatch(cmpText);
        if (same != null) {
          final toV = double.tryParse(same.group(1)!);
          if (toV != null) {
            final isRatio = _isRatioName(rawName);
            final unit = isRatio ? null : (same.group(2) ?? sharedUnit);
            comparisons.add(
              ParsedComparisonItem(
                name: rawName,
                direction: 'same',
                fromValue: toV,
                toValue: toV,
                unit: unit,
                deltaLabel: 'No change',
                patternNote: same.group(3)?.trim(),
                isRatio: isRatio,
              ),
            );
            continue;
          }
        }

        // Pattern 3: Single-date snapshot reading ("— 242 mg/dL", ": 158 (below 200)")
        final snap = _snapshotDashRe.firstMatch(rest);
        if (snap != null) {
          final isRatio = _isRatioName(rawName);
          final rawVal = snap.group(1)!.trim();
          final explicitUnit = snap.group(2);
          final refOrNote = snap.group(3)?.trim();
          final effectiveUnit = isRatio
              ? null
              : (explicitUnit ?? (rawVal.toLowerCase() == 'unavailable' ? null : sharedUnit));
          snapshotReadings.add(
            ParsedSnapshotReading(
              name: rawName,
              valueText: rawVal,
              unit: effectiveUnit,
              referenceText: refOrNote,
              statusText: isExplicitCriticalStatus(refOrNote) ? refOrNote : null,
              statusEmoji: emoji,
              isRatio: isRatio,
            ),
          );
          continue;
        }
      }

      // Legacy Report N bullet parsing (kept backward-compatible)
      final metricMatch = _boldMetricRe.firstMatch(content);
      if (metricMatch != null) {
        final name = metricMatch.group(1)!.trim();
        final desc = metricMatch.group(2)!.trim();
        metrics.add(_parseMetricItem(name, desc));
      } else {
        plainBullets.add(
          emoji == null ? content : '$emoji $content',
        );
      }
    } else if (!seenBullet) {
      intro.add(line);
    } else {
      closing.add(line);
    }
  }

  final lowerAll = rawText.toLowerCase();
  final isSynthetic =
      lowerAll.contains('synthetic') ||
      lowerAll.contains('software-test') ||
      lowerAll.contains('not clinical findings') ||
      lowerAll.contains('not for clinical use');

  return ParsedReportReply(
    introParagraphs: intro,
    metrics: metrics,
    snapshotReadings: snapshotReadings,
    comparisons: comparisons,
    plainBullets: plainBullets,
    closingNotes: closing,
    isSyntheticNotice: isSynthetic,
  );
}

ParsedMetricItem _parseMetricItem(String name, String description) {
  final isRatio = _isRatioName(name);
  final unitMatch = isRatio ? null : _unitRe.firstMatch(description);
  final unit = unitMatch?.group(1);

  String? status;
  final statusMatch = _statusRe.firstMatch(description);
  if (statusMatch != null) {
    final candidate = statusMatch.group(1)!.trim();
    if (candidate.isNotEmpty) {
      status = '${candidate[0].toUpperCase()}${candidate.substring(1)}';
    }
  }

  String? targetText;
  double? targetValue;
  final targetMatch = _targetRe.firstMatch(description);
  if (targetMatch != null) {
    targetText = targetMatch.group(1)!.trim();
    final numMatch = _numberOnlyRe.firstMatch(targetText);
    if (numMatch != null) {
      targetValue = double.tryParse(numMatch.group(1)!);
    }
  }

  final readings = _extractReadings(description);

  return ParsedMetricItem(
    name: name,
    description: description,
    readings: readings,
    unit: unit,
    status: status,
    targetText: targetText,
    targetValue: targetValue,
    isRatio: isRatio,
  );
}

List<ParsedReadingPoint> _extractReadings(String description) {
  final byReport = <int, ParsedReadingPoint>{};

  for (final m in _reportValPattern.allMatches(description)) {
    final val = double.tryParse(m.group(1)!);
    final num = int.tryParse(m.group(2)!);
    final date = m.group(3);
    if (val != null && num != null) {
      byReport[num] = ParsedReadingPoint(
        label: 'R$num',
        value: val,
        date: date,
      );
    }
  }

  final bothDateMatch = RegExp(
    r'Report\s*(\d+)\s+and\s+[\d.]+\s*in\s*Report\s*(\d+)\s*\(both\s*(\d{4}-\d{2}-\d{2})\)',
    caseSensitive: false,
  ).firstMatch(description);
  if (bothDateMatch != null) {
    final rA = int.tryParse(bothDateMatch.group(1)!);
    final rB = int.tryParse(bothDateMatch.group(2)!);
    final sharedDate = bothDateMatch.group(3);
    if (rA != null && byReport.containsKey(rA)) {
      final old = byReport[rA]!;
      byReport[rA] = ParsedReadingPoint(
        label: old.label,
        value: old.value,
        date: old.date ?? sharedDate,
      );
    }
    if (rB != null && byReport.containsKey(rB)) {
      final old = byReport[rB]!;
      byReport[rB] = ParsedReadingPoint(
        label: old.label,
        value: old.value,
        date: old.date ?? sharedDate,
      );
    }
  }

  final rangeMatch = _rangeLeadRe.firstMatch(description);
  if (rangeMatch != null) {
    final numbers = _numberOnlyRe
        .allMatches(rangeMatch.group(1)!)
        .map((m) => double.tryParse(m.group(1)!))
        .whereType<double>()
        .toList();
    final startIdx = int.tryParse(rangeMatch.group(2)!) ?? 1;
    final endIdx = int.tryParse(rangeMatch.group(3)!) ?? startIdx;
    if (numbers.length == (endIdx - startIdx + 1)) {
      for (var i = 0; i < numbers.length; i++) {
        final reportNum = startIdx + i;
        byReport.putIfAbsent(
          reportNum,
          () => ParsedReadingPoint(label: 'R$reportNum', value: numbers[i]),
        );
      }
    }
  }

  final thenMatch = _thenReportRe.firstMatch(description);
  if (thenMatch != null) {
    final val = double.tryParse(thenMatch.group(1)!);
    final reportNum = int.tryParse(thenMatch.group(2)!);
    final date = thenMatch.group(3);
    if (val != null && reportNum != null) {
      byReport.putIfAbsent(
        reportNum,
        () => ParsedReadingPoint(
          label: 'R$reportNum',
          value: val,
          date: date,
        ),
      );
    }
  }

  final fallbackDate = _dateInParensRe.firstMatch(description)?.group(1);
  if (byReport.length == 1 && fallbackDate != null) {
    final onlyKey = byReport.keys.first;
    final old = byReport[onlyKey]!;
    if (old.date == null) {
      byReport[onlyKey] = ParsedReadingPoint(
        label: old.label,
        value: old.value,
        date: fallbackDate,
      );
    }
  }

  final keys = byReport.keys.toList()..sort();
  return [for (final k in keys) byReport[k]!];
}

/// Renders rich inline **bold** and *italic* segments cleanly without raw asterisks.
Widget _buildRichText(
  String text, {
  required TextStyle baseStyle,
  required Color boldColor,
}) {
  final spans = <TextSpan>[];
  final pattern = RegExp(r'\*\*(.+?)\*\*|\*([^*\n]+?)\*');
  var last = 0;
  for (final match in pattern.allMatches(text)) {
    if (match.start > last) {
      spans.add(TextSpan(text: text.substring(last, match.start)));
    }
    final boldText = match.group(1);
    final italicText = match.group(2);
    if (boldText != null) {
      spans.add(
        TextSpan(
          text: boldText,
          style: baseStyle.copyWith(
            fontWeight: FontWeight.w700,
            color: boldColor,
          ),
        ),
      );
    } else if (italicText != null) {
      spans.add(
        TextSpan(
          text: italicText,
          style: baseStyle.copyWith(fontStyle: FontStyle.italic),
        ),
      );
    }
    last = match.end;
  }
  if (last < text.length) {
    spans.add(TextSpan(text: text.substring(last)));
  }
  if (spans.isEmpty) {
    return Text(text, style: baseStyle);
  }
  return SelectableText.rich(TextSpan(style: baseStyle, children: spans));
}

String _formatCompactValue(double v) {
  if (v == v.roundToDouble()) return v.toInt().toString();
  final fixed2 = v.toStringAsFixed(2);
  if (fixed2.endsWith('0')) return v.toStringAsFixed(1);
  return fixed2;
}

String _formatDelta(double delta, String? unit) {
  if (delta.abs() < 0.0001) return 'No change';
  final arrow = delta > 0 ? '↑' : '↓';
  final sign = delta > 0 ? '+' : '−';
  final mag = _formatCompactValue(delta.abs());
  return unit == null ? '$arrow $sign$mag' : '$arrow $sign$mag $unit';
}

/// Factual trend shape computed strictly from numeric ordering — never
/// interprets whether higher or lower is clinically better.
String _describeTrendPattern(List<ParsedReadingPoint> points) {
  final vals = [for (final p in points) if (p.hasValue) p.value!];
  if (vals.length < 3) return '';
  var up = 0;
  var down = 0;
  for (var i = 1; i < vals.length; i++) {
    final d = vals[i] - vals[i - 1];
    if (d > 0.0001) {
      up++;
    } else if (d < -0.0001) {
      down++;
    }
  }
  if (up == 0 && down == 0) return 'Unchanged';
  if (up > 0 && down == 0) return 'Steady rise';
  if (down > 0 && up == 0) return 'Steady drop';
  return 'Up & down ($up↑ · $down↓)';
}

/// Adaptive renderer for verified chatbot replies.
///
/// - Short 1–3 line answers, urgent notices, clarifications, and out-of-scope
///   messages render as calm formatted prose (no charts or card clutter).
/// - Multi-date trend chains (`→`) and `Report N` histories render an
///   interactive Trend Card with a smooth line chart, step-by-step flow strip,
///   and Chart / Readings view toggle.
/// - Comparison bullets (`went up/down from X to Y`) render visual Old → New
///   comparison cards with factual delta pills.
/// - Single-date snapshots with 3+ readings render a clean 2-column readings
///   grid separating measured values from unitless ratios.
///
/// Strictly presentation-only: never invents values, units, ranges, or
/// clinical classifications. Defaults [showCharts] to `false` for legacy callers.
class ReportChatRichContent extends StatelessWidget {
  final String text;
  final bool isOutOfScope;
  final bool showCharts;
  final List<dynamic> evidence;
  final VoidCallback? onCopy;

  const ReportChatRichContent({
    super.key,
    required this.text,
    this.isOutOfScope = false,
    this.showCharts = false,
    this.evidence = const [],
    this.onCopy,
  });

  Widget _buildPlainMarkdown(
    TextStyle baseStyle,
    Color boldColor,
    Color bulletColor,
  ) {
    final lines = text.replaceAll('\r\n', '\n').split('\n');
    final children = <Widget>[];
    for (final rawLine in lines) {
      final line = rawLine.trim();
      if (line.isEmpty) {
        if (children.isNotEmpty) children.add(const SizedBox(height: 8));
        continue;
      }
      final bulletMatch = _bulletLineRe.firstMatch(line);
      if (bulletMatch != null) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 8, right: 10),
                  child: Container(
                    width: 6,
                    height: 6,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: bulletColor,
                    ),
                  ),
                ),
                Expanded(
                  child: _buildRichText(
                    bulletMatch.group(1)!.trim(),
                    baseStyle: baseStyle,
                    boldColor: boldColor,
                  ),
                ),
              ],
            ),
          ),
        );
      } else {
        children.add(
          Padding(
            padding: const EdgeInsets.only(bottom: 4),
            child: _buildRichText(
              line,
              baseStyle: baseStyle,
              boldColor: boldColor,
            ),
          ),
        );
      }
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final baseStyle = theme.textTheme.bodyLarge!.copyWith(
      color: colors.onSurface,
      height: 1.5,
    );

    if (!showCharts || isOutOfScope) {
      return _buildPlainMarkdown(baseStyle, colors.onSurface, colors.primary);
    }

    final parsed = parseReportReply(text);
    final evidenceSeries = parseEvidenceSeries(evidence);

    // Format-agnostic enrichment from verified structured evidence (works for v1, v2, or any prose):
    final trendItems = <ParsedMetricItem>[
      for (final m in parsed.metrics)
        if (m.hasChart) m,
    ];
    if (trendItems.isEmpty) {
      for (final entry in evidenceSeries.entries) {
        if (entry.value.length >= 3) {
          final meta = _knownMetricMeta[entry.key];
          trendItems.add(
            ParsedMetricItem(
              name: _humanizeParamId(entry.key),
              description: '',
              readings: entry.value,
              unit: meta?.unit,
              isRatio: meta?.isRatio ?? _isRatioName(entry.key),
            ),
          );
        }
      }
    }

    final comparisonItems = <ParsedComparisonItem>[];
    if (parsed.comparisons.isNotEmpty) {
      for (final c in parsed.comparisons) {
        final key = _normalizeMetricKey(c.name);
        final ev = evidenceSeries[key];
        final hasTwo = ev != null && ev.length == 2;
        comparisonItems.add(
          ParsedComparisonItem(
            name: c.name,
            direction: c.direction,
            fromValue: c.fromValue,
            toValue: c.toValue,
            unit: c.unit,
            deltaLabel: c.deltaLabel,
            patternNote: c.patternNote,
            isRatio: c.isRatio,
            fromDate: c.fromDate ?? (hasTwo ? ev.first.date : null),
            toDate: c.toDate ?? (hasTwo ? ev.last.date : null),
          ),
        );
      }
    } else if (trendItems.isEmpty) {
      for (final entry in evidenceSeries.entries) {
        if (entry.value.length == 2) {
          final first = entry.value.first;
          final last = entry.value.last;
          final fromV = first.value!;
          final toV = last.value!;
          final diff = toV - fromV;
          final meta = _knownMetricMeta[entry.key];
          final isRatio = meta?.isRatio ?? _isRatioName(entry.key);
          final unit = isRatio ? null : meta?.unit;
          final dir = diff.abs() < 0.0001
              ? 'same'
              : diff > 0
              ? 'up'
              : 'down';
          final sign = diff > 0 ? '+' : '−';
          final magStr = _formatCompactValue(diff.abs());
          final unitSuffix = unit == null ? '' : ' $unit';
          comparisonItems.add(
            ParsedComparisonItem(
              name: _humanizeParamId(entry.key),
              direction: dir,
              fromValue: fromV,
              toValue: toV,
              unit: unit,
              deltaLabel: dir == 'same' ? 'No change' : '$sign$magStr$unitSuffix',
              isRatio: isRatio,
              fromDate: first.date,
              toDate: last.date,
            ),
          );
        }
      }
    }

    final snapshotItems = <ParsedSnapshotReading>[];
    if (parsed.snapshotReadings.isNotEmpty) {
      for (final s in parsed.snapshotReadings) {
        final key = _normalizeMetricKey(s.name);
        final ev = evidenceSeries[key];
        final singleDate = ev != null && ev.length == 1 ? ev.first.date : null;
        snapshotItems.add(
          ParsedSnapshotReading(
            name: s.name,
            valueText: s.valueText,
            unit: s.unit,
            referenceText: s.referenceText,
            statusText: s.statusText,
            statusEmoji: s.statusEmoji,
            isRatio: s.isRatio,
            date: s.date ?? singleDate,
          ),
        );
      }
    } else if (trendItems.isEmpty &&
        comparisonItems.isEmpty &&
        evidenceSeries.length >= 3) {
      for (final entry in evidenceSeries.entries) {
        if (entry.value.isNotEmpty) {
          final latest = entry.value.last;
          final meta = _knownMetricMeta[entry.key];
          snapshotItems.add(
            ParsedSnapshotReading(
              name: _humanizeParamId(entry.key),
              valueText: _formatCompactValue(latest.value!),
              unit: meta?.unit,
              isRatio: meta?.isRatio ?? _isRatioName(entry.key),
              date: latest.date,
            ),
          );
        }
      }
    }

    // Show ONE consistent visual pattern per reply (never mix different chart
    // styles inside the same answer):
    //   1) Multi-date trends (3+ dates or arrow chains) -> ALL Line Chart cards
    //   2) Two-date comparisons -> ALL uniform Comparison Arrow cards
    //   3) Single-date snapshots (3+ readings) -> ALL uniform Box Grid tiles
    // Always display the exact AI answer/explanation text directly underneath.
    final hasTrendCharts = trendItems.isNotEmpty;
    final hasComparisons = !hasTrendCharts && comparisonItems.isNotEmpty;
    final hasSnapshotGrid =
        !hasTrendCharts && !hasComparisons && snapshotItems.length >= 3;
    final hasAdaptiveVisual =
        hasTrendCharts || hasComparisons || hasSnapshotGrid;

    if (!hasAdaptiveVisual) {
      return _buildPlainMarkdown(baseStyle, colors.onSurface, colors.primary);
    }

    final smallBody = theme.textTheme.bodyMedium!.copyWith(
      color: colors.onSurface,
      height: 1.45,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // 1) Consistent visual charts at the top
        if (hasTrendCharts) ...[
          for (var i = 0; i < trendItems.length; i++) ...[
            if (i > 0) const SizedBox(height: 10),
            _TrendSeriesCard(item: trendItems[i]),
          ],
        ] else if (hasComparisons) ...[
          _ComparisonListCard(
            items: comparisonItems,
            evidenceSeries: evidenceSeries,
          ),
        ] else if (hasSnapshotGrid) ...[
          _SnapshotReadingsGrid(
            readings: snapshotItems,
            evidenceSeries: evidenceSeries,
          ),
        ],

        // 2) Simple factual consolidation summary (no raw bullet wall repeated
        //    under the charts; full raw text stays in "View complete details").
        const SizedBox(height: 12),
        Divider(
          height: 1,
          color: colors.outlineVariant.withValues(alpha: 0.6),
        ),
        const SizedBox(height: 10),
        if (parsed.introParagraphs.isNotEmpty) ...[
          for (final para in parsed.introParagraphs)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: _buildRichText(
                para,
                baseStyle: smallBody,
                boldColor: colors.onSurface,
              ),
            ),
        ],
        _ConsolidatedSummaryCard(
          trends: trendItems,
          comparisons: comparisonItems,
          snapshots: snapshotItems,
        ),
        if (parsed.plainBullets.isNotEmpty) ...[
          const SizedBox(height: 8),
          for (final bullet in parsed.plainBullets)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Padding(
                    padding: const EdgeInsets.only(top: 7, right: 8),
                    child: Container(
                      width: 5,
                      height: 5,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: colors.primary,
                      ),
                    ),
                  ),
                  Expanded(
                    child: _buildRichText(
                      bullet,
                      baseStyle: smallBody,
                      boldColor: colors.onSurface,
                    ),
                  ),
                ],
              ),
            ),
        ],
        if (parsed.closingNotes.isNotEmpty) ...[
          const SizedBox(height: 8),
          for (final note in parsed.closingNotes)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: _buildRichText(
                note,
                baseStyle: theme.textTheme.bodySmall!.copyWith(
                  color: colors.onSurfaceVariant,
                  height: 1.4,
                ),
                boldColor: colors.onSurface,
              ),
            ),
        ],

        // Complete details bottom sheet trigger when rich structured data is displayed
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerLeft,
          child: InkWell(
            borderRadius: BorderRadius.circular(999),
            onTap: () => _showFullDetailsSheet(
              context,
              fullText: text,
              trends: trendItems,
              comparisons: comparisonItems,
              snapshots: snapshotItems,
              evidenceSeries: evidenceSeries,
            ),
            child: Container(
              padding: const EdgeInsets.symmetric(
                horizontal: 10,
                vertical: 5,
              ),
              decoration: BoxDecoration(
                color: colors.secondary.withValues(alpha: 0.45),
                borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: colors.outlineVariant.withValues(alpha: 0.8),
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.analytics_outlined,
                      size: 13,
                      color: colors.primary,
                    ),
                    const SizedBox(width: 5),
                    Text(
                      'View complete details',
                      style: theme.textTheme.labelSmall?.copyWith(
                        color: colors.primary,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
      ],
    );
  }
}

class _SnapshotReadingsGrid extends StatelessWidget {
  final List<ParsedSnapshotReading> readings;
  final Map<String, List<ParsedReadingPoint>> evidenceSeries;

  const _SnapshotReadingsGrid({
    required this.readings,
    this.evidenceSeries = const {},
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final measured = readings.where((r) => !r.isRatio).toList(growable: false);
    final ratios = readings.where((r) => r.isRatio).toList(growable: false);

    Widget buildGrid(List<ParsedSnapshotReading> items, {bool bento = false}) {
      return LayoutBuilder(
        builder: (context, constraints) {
          final columns = constraints.maxWidth < 300 ? 1 : 2;
          const gap = 8.0;
          final tileWidth =
              (constraints.maxWidth - gap * (columns - 1)) / columns;
          if (bento && items.length >= 3 && columns == 2) {
            final hero = items.first;
            final rest = items.sublist(1);
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                _ReadingTile(
                  reading: hero,
                  isHero: true,
                  history: evidenceSeries[_normalizeMetricKey(hero.name)] ??
                      const [],
                ),
                const SizedBox(height: gap),
                Wrap(
                  spacing: gap,
                  runSpacing: gap,
                  children: [
                    for (final r in rest)
                      SizedBox(
                        width: tileWidth,
                        child: _ReadingTile(
                          reading: r,
                          history:
                              evidenceSeries[_normalizeMetricKey(r.name)] ??
                                  const [],
                        ),
                      ),
                  ],
                ),
              ],
            );
          }
          return Wrap(
            spacing: gap,
            runSpacing: gap,
            children: [
              for (final r in items)
                SizedBox(
                  width: tileWidth,
                  child: _ReadingTile(
                    reading: r,
                    history: evidenceSeries[_normalizeMetricKey(r.name)] ??
                        const [],
                  ),
                ),
            ],
          );
        },
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Row(
            children: [
              Icon(
                Icons.grid_view_rounded,
                size: 14,
                color: colors.onSurfaceVariant,
              ),
              const SizedBox(width: 6),
              Text(
                '${readings.length} readings',
                style: theme.textTheme.labelSmall?.copyWith(
                  color: colors.onSurfaceVariant,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
        ),
        if (measured.isNotEmpty) buildGrid(measured, bento: false),
        if (ratios.isNotEmpty) ...[
          if (measured.isNotEmpty) ...[
            const SizedBox(height: 10),
            Text(
              'Calculated ratios (no units)',
              style: theme.textTheme.labelSmall?.copyWith(
                color: colors.onSurfaceVariant,
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 6),
          ],
          buildGrid(ratios),
        ],
      ],
    );
  }
}

class _CriticalBadge extends StatelessWidget {
  const _CriticalBadge();

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: colors.error.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: colors.error.withValues(alpha: 0.6)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.error_outline_rounded, size: 11, color: colors.error),
          const SizedBox(width: 3),
          Text(
            'Critical',
            style: TextStyle(
              color: colors.error,
              fontSize: 10,
              fontWeight: FontWeight.w700,
            ),
          ),
        ],
      ),
    );
  }
}

class _ReadingTile extends StatelessWidget {
  final ParsedSnapshotReading reading;
  final List<ParsedReadingPoint> history;
  final bool isHero;

  const _ReadingTile({
    required this.reading,
    this.history = const [],
    this.isHero = false,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;
    final isCritical = reading.isCritical;
    final numStyle = (isHero
            ? theme.textTheme.headlineSmall
            : theme.textTheme.titleMedium)
        ?.copyWith(
      color: isCritical ? colors.error : colors.onSurface,
      fontWeight: FontWeight.w800,
      fontFeatures: const [FontFeature.tabularFigures()],
      height: 1.15,
    );

    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: () => _showMetricDetailSheet(
          context,
          title: reading.name,
          valueText: reading.valueText,
          unit: reading.isRatio ? null : reading.unit,
          date: reading.date,
          referenceText: reading.referenceText,
          statusText: reading.statusText,
          isCritical: isCritical,
          history: history,
        ),
        child: Container(
          padding: EdgeInsets.symmetric(
            horizontal: isHero ? 14 : 11,
            vertical: isHero ? 13 : 9,
          ),
          decoration: BoxDecoration(
            color: isCritical
                ? colors.errorContainer.withValues(alpha: isDark ? 0.45 : 0.62)
                : isHero
                ? colors.primary.withValues(alpha: isDark ? 0.14 : 0.08)
                : colors.surfaceContainerHighest.withValues(
                    alpha: isDark ? 0.45 : 0.55,
                  ),
            borderRadius: BorderRadius.circular(isHero ? 14 : 12),
            border: Border.all(
              color: isCritical
                  ? colors.error
                  : isHero
                  ? colors.primary.withValues(alpha: 0.45)
                  : colors.outlineVariant.withValues(alpha: 0.7),
              width: isCritical || isHero ? 1.4 : 1.0,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  if (reading.statusEmoji != null) ...[
                    Text(
                      reading.statusEmoji!,
                      style: const TextStyle(fontSize: 12),
                    ),
                    const SizedBox(width: 4),
                  ],
                  Expanded(
                    child: Text(
                      reading.name,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.labelSmall?.copyWith(
                        color: isCritical
                            ? colors.error
                            : colors.onSurfaceVariant,
                        fontWeight: FontWeight.w600,
                        height: 1.2,
                      ),
                    ),
                  ),
                  if (isCritical) ...[
                    const SizedBox(width: 4),
                    const _CriticalBadge(),
                  ],
                ],
              ),
              const SizedBox(height: 5),
              Wrap(
                crossAxisAlignment: WrapCrossAlignment.end,
                spacing: 4,
                children: [
                  Text(reading.valueText, style: numStyle),
                  if (!reading.isRatio && reading.unit != null)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 1),
                      child: Text(
                        reading.unit!,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: colors.onSurfaceVariant,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                ],
              ),
              if (reading.referenceText != null &&
                  reading.referenceText!.isNotEmpty) ...[
                const SizedBox(height: 3),
                Text(
                  reading.referenceText!,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.labelSmall?.copyWith(
                    color: colors.onSurfaceVariant,
                    fontSize: 10.5,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _ComparisonListCard extends StatelessWidget {
  final List<ParsedComparisonItem> items;
  final Map<String, List<ParsedReadingPoint>> evidenceSeries;

  const _ComparisonListCard({
    required this.items,
    this.evidenceSeries = const {},
  });

  Widget _buildCard(
    BuildContext context,
    ParsedComparisonItem item, {
    required bool isHero,
  }) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;
    final accent = item.isCritical ? colors.error : colors.primary;

    return Material(
      color: Colors.transparent,
      child: InkWell(
        borderRadius: BorderRadius.circular(isHero ? 14 : 12),
        onTap: () => _showMetricDetailSheet(
          context,
          title: item.name,
          valueText: _formatCompactValue(item.toValue),
          unit: item.isRatio ? null : item.unit,
          date: item.toDate,
          fromValueText: item.fromValue == null
              ? null
              : _formatCompactValue(item.fromValue!),
          fromDate: item.fromDate,
          deltaLabel: item.deltaLabel,
          direction: item.direction,
          referenceText: item.patternNote,
          isCritical: item.isCritical,
          history: evidenceSeries[_normalizeMetricKey(item.name)] ?? const [],
        ),
        child: Container(
          padding: EdgeInsets.all(isHero ? 14 : 10),
          decoration: BoxDecoration(
            color: item.isCritical
                ? colors.errorContainer.withValues(alpha: isDark ? 0.45 : 0.62)
                : isHero
                ? colors.primary.withValues(alpha: isDark ? 0.14 : 0.08)
                : colors.surfaceContainerHighest.withValues(
                    alpha: isDark ? 0.42 : 0.5,
                  ),
            borderRadius: BorderRadius.circular(isHero ? 14 : 12),
            border: Border.all(
              color: item.isCritical
                  ? colors.error
                  : isHero
                  ? colors.primary.withValues(alpha: 0.45)
                  : colors.outlineVariant.withValues(alpha: 0.7),
              width: item.isCritical || isHero ? 1.4 : 1.0,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      item.name,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: (isHero
                              ? theme.textTheme.labelLarge
                              : theme.textTheme.labelSmall)
                          ?.copyWith(
                        color: item.isCritical
                            ? colors.error
                            : isHero
                            ? colors.onSurface
                            : colors.onSurfaceVariant,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  if (item.isCritical) ...[
                    const _CriticalBadge(),
                    const SizedBox(width: 4),
                  ],
                  if (item.deltaLabel != null)
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 7,
                        vertical: 2,
                      ),
                      decoration: BoxDecoration(
                        color: colors.secondary.withValues(alpha: 0.85),
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: Text(
                        item.direction == 'up'
                            ? '↑ ${item.deltaLabel}'
                            : item.direction == 'down'
                            ? '↓ ${item.deltaLabel}'
                            : item.deltaLabel!,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: colors.onSurface,
                          fontSize: isHero ? 11 : 10,
                          fontWeight: FontWeight.w700,
                          fontFeatures: const [FontFeature.tabularFigures()],
                        ),
                      ),
                    ),
                ],
              ),
              if (item.fromDate != null && item.toDate != null) ...[
                const SizedBox(height: 2),
                Text(
                  '${item.fromDate} → ${item.toDate}',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.labelSmall?.copyWith(
                    color: colors.onSurfaceVariant,
                    fontSize: 10,
                  ),
                ),
              ],
              if (isHero &&
                  item.fromValue != null &&
                  item.direction != 'same') ...[
                const SizedBox(height: 8),
                SizedBox(
                  height: 44,
                  width: double.infinity,
                  child: CustomPaint(
                    painter: _SlopeSparklinePainter(
                      fromValue: item.fromValue!,
                      toValue: item.toValue,
                      accentColor: accent,
                      baselineColor: colors.outlineVariant,
                    ),
                  ),
                ),
              ],
              SizedBox(height: isHero ? 6 : 5),
              Wrap(
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 5,
                runSpacing: 3,
                children: [
                  if (item.fromValue != null && item.direction != 'same') ...[
                    Text(
                      _formatCompactValue(item.fromValue!),
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                    Icon(
                      Icons.arrow_forward_rounded,
                      size: 13,
                      color: accent,
                    ),
                  ],
                  Text(
                    '${_formatCompactValue(item.toValue)}${item.isRatio || item.unit == null ? '' : ' ${item.unit}'}',
                    style: (isHero
                            ? theme.textTheme.titleLarge
                            : theme.textTheme.titleSmall)
                        ?.copyWith(
                      color: colors.onSurface,
                      fontWeight: FontWeight.w800,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                  if (item.patternNote != null && item.patternNote!.isNotEmpty)
                    Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 6,
                        vertical: 2,
                      ),
                      decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(6),
                        border: Border.all(color: colors.outlineVariant),
                      ),
                      child: Text(
                        item.patternNote!,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: colors.onSurfaceVariant,
                          fontSize: 10,
                        ),
                      ),
                    ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) return const SizedBox.shrink();
    const gap = 8.0;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < items.length; i++) ...[
          if (i > 0) const SizedBox(height: gap),
          _buildCard(context, items[i], isHero: false),
        ],
      ],
    );
  }
}

class _SlopeSparklinePainter extends CustomPainter {
  final double fromValue;
  final double toValue;
  final Color accentColor;
  final Color baselineColor;

  _SlopeSparklinePainter({
    required this.fromValue,
    required this.toValue,
    required this.accentColor,
    required this.baselineColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    const padX = 12.0;
    const padY = 9.0;
    final goingUp = toValue > fromValue;
    final goingDown = toValue < fromValue;

    final startY = goingUp
        ? size.height - padY
        : goingDown
        ? padY
        : size.height / 2;
    final endY = goingUp
        ? padY
        : goingDown
        ? size.height - padY
        : size.height / 2;

    final p1 = Offset(padX, startY);
    final p2 = Offset(size.width - padX - 4, endY);
    final ctrl1 = Offset(p1.dx + (p2.dx - p1.dx) * 0.45, p1.dy);
    final ctrl2 = Offset(p1.dx + (p2.dx - p1.dx) * 0.55, p2.dy);

    // Subtle baseline
    canvas.drawLine(
      Offset(0, size.height - 2),
      Offset(size.width, size.height - 2),
      Paint()
        ..color = baselineColor.withValues(alpha: 0.4)
        ..strokeWidth = 1,
    );

    final curve = Path()
      ..moveTo(p1.dx, p1.dy)
      ..cubicTo(ctrl1.dx, ctrl1.dy, ctrl2.dx, ctrl2.dy, p2.dx, p2.dy);

    final area = Path.from(curve)
      ..lineTo(p2.dx, size.height - 2)
      ..lineTo(p1.dx, size.height - 2)
      ..close();
    canvas.drawPath(
      area,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            accentColor.withValues(alpha: 0.25),
            accentColor.withValues(alpha: 0.02),
          ],
        ).createShader(Rect.fromLTWH(0, 0, size.width, size.height)),
    );

    canvas.drawPath(
      curve,
      Paint()
        ..color = accentColor
        ..strokeWidth = 2.6
        ..strokeCap = StrokeCap.round
        ..style = PaintingStyle.stroke,
    );

    // Start & end dots
    canvas.drawCircle(p1, 4, Paint()..color = accentColor.withValues(alpha: 0.65));
    canvas.drawCircle(p2, 4.5, Paint()..color = accentColor);
    canvas.drawCircle(p2, 2, Paint()..color = Colors.white);

    // Crisp directional arrowhead near end point
    final dirAngle = math.atan2(p2.dy - ctrl2.dy, p2.dx - ctrl2.dx);
    const headLen = 7.0;
    final tip = Offset(p2.dx + 4 * math.cos(dirAngle), p2.dy + 4 * math.sin(dirAngle));
    final arrowPath = Path()
      ..moveTo(tip.dx, tip.dy)
      ..lineTo(
        tip.dx - headLen * math.cos(dirAngle - 0.55),
        tip.dy - headLen * math.sin(dirAngle - 0.55),
      )
      ..moveTo(tip.dx, tip.dy)
      ..lineTo(
        tip.dx - headLen * math.cos(dirAngle + 0.55),
        tip.dy - headLen * math.sin(dirAngle + 0.55),
      );
    canvas.drawPath(
      arrowPath,
      Paint()
        ..color = accentColor
        ..strokeWidth = 2
        ..strokeCap = StrokeCap.round
        ..style = PaintingStyle.stroke,
    );
  }

  @override
  bool shouldRepaint(covariant _SlopeSparklinePainter oldDelegate) =>
      oldDelegate.fromValue != fromValue ||
      oldDelegate.toValue != toValue ||
      oldDelegate.accentColor != accentColor;
}

class _TrendSeriesCard extends StatefulWidget {
  final ParsedMetricItem item;

  const _TrendSeriesCard({required this.item});

  @override
  State<_TrendSeriesCard> createState() => _TrendSeriesCardState();
}

class _TrendSeriesCardState extends State<_TrendSeriesCard> {
  bool _showTable = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;
    final item = widget.item;
    final numeric = item.numericReadings;
    final first = numeric.first.value!;
    final last = numeric.last.value!;
    final netDelta = last - first;
    final patternText = _describeTrendPattern(item.readings);
    final isCritical = item.isCritical;
    final accentColor = isCritical ? colors.error : colors.primary;

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isCritical
            ? colors.errorContainer.withValues(alpha: isDark ? 0.45 : 0.62)
            : colors.surfaceContainerHighest.withValues(
                alpha: isDark ? 0.36 : 0.45,
              ),
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: isCritical
              ? colors.error
              : colors.outlineVariant.withValues(alpha: 0.75),
          width: isCritical ? 1.4 : 1.0,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Header: Metric name + unit + View toggle (Chart | Readings)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.isRatio || item.unit == null
                          ? item.name
                          : '${item.name} (${item.unit})',
                      style: theme.textTheme.titleSmall?.copyWith(
                        color: isCritical ? colors.error : colors.onSurface,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    const SizedBox(height: 5),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        if (isCritical) const _CriticalBadge(),
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 3,
                          ),
                          decoration: BoxDecoration(
                            color: colors.secondary.withValues(alpha: 0.85),
                            borderRadius: BorderRadius.circular(999),
                          ),
                          child: Text(
                            _formatDelta(
                              netDelta,
                              item.isRatio ? null : item.unit,
                            ),
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurface,
                              fontWeight: FontWeight.w700,
                              fontFeatures: const [
                                FontFeature.tabularFigures(),
                              ],
                            ),
                          ),
                        ),
                        if (patternText.isNotEmpty)
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color: colors.surface,
                              borderRadius: BorderRadius.circular(999),
                              border: Border.all(color: colors.outlineVariant),
                            ),
                            child: Text(
                              patternText,
                              style: theme.textTheme.labelSmall?.copyWith(
                                color: colors.onSurfaceVariant,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                      ],
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              // Segmented pill toggle (uses InkWell, NOT ActionChip)
              Container(
                decoration: BoxDecoration(
                  color: colors.surface,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: colors.outlineVariant),
                ),
                padding: const EdgeInsets.all(2),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    _TogglePill(
                      label: 'Chart',
                      selected: !_showTable,
                      onTap: () => setState(() => _showTable = false),
                    ),
                    _TogglePill(
                      label: 'List',
                      selected: _showTable,
                      onTap: () => setState(() => _showTable = true),
                    ),
                  ],
                ),
              ),
            ],
          ),

          const SizedBox(height: 12),

          if (!_showTable) ...[
            // Smooth trend line chart
            Container(
              padding: const EdgeInsets.fromLTRB(10, 14, 10, 8),
              decoration: BoxDecoration(
                color: colors.surface,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                  color: colors.outlineVariant.withValues(alpha: 0.65),
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  SizedBox(
                    height: 118,
                    child: CustomPaint(
                      painter: _MetricLineChartPainter(
                        readings: numeric,
                        accentColor: accentColor,
                        gridColor: colors.outlineVariant.withValues(alpha: 0.55),
                        labelColor: colors.onSurface,
                        mutedColor: colors.onSurfaceVariant,
                        targetValue: item.targetValue,
                        targetLabel: item.targetText,
                      ),
                    ),
                  ),
                  const SizedBox(height: 6),
                  Row(
                    children: [
                      for (final pt in numeric)
                        Expanded(
                          child: Text(
                            pt.label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            textAlign: TextAlign.center,
                            style: theme.textTheme.labelSmall?.copyWith(
                              fontSize: 10,
                              fontWeight: FontWeight.w600,
                              color: colors.onSurfaceVariant,
                            ),
                          ),
                        ),
                    ],
                  ),
                ],
              ),
            ),

            // Horizontal step-by-step flow strip (shows exact month-to-month jumps)
            const SizedBox(height: 8),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (var i = 0; i < item.readings.length; i++) ...[
                    if (i > 0)
                      Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 4),
                        child: Icon(
                          Icons.arrow_forward_rounded,
                          size: 13,
                          color: colors.onSurfaceVariant.withValues(alpha: 0.7),
                        ),
                      ),
                    _StepChip(
                      point: item.readings[i],
                      previous: _previousNumeric(item.readings, i),
                    ),
                  ],
                ],
              ),
            ),
          ] else ...[
            // Clean readings table
            Container(
              decoration: BoxDecoration(
                color: colors.surface,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                  color: colors.outlineVariant.withValues(alpha: 0.65),
                ),
              ),
              child: Column(
                children: [
                  Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 8,
                    ),
                    child: Row(
                      children: [
                        Expanded(
                          flex: 3,
                          child: Text(
                            'Date',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        Expanded(
                          flex: 2,
                          child: Text(
                            item.isRatio || item.unit == null
                                ? 'Value'
                                : 'Value (${item.unit})',
                            textAlign: TextAlign.right,
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        Expanded(
                          flex: 2,
                          child: Text(
                            'Change',
                            textAlign: TextAlign.right,
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  for (var i = 0; i < item.readings.length; i++) ...[
                    Divider(
                      height: 1,
                      color: colors.outlineVariant.withValues(alpha: 0.5),
                    ),
                    _TrendTableRow(
                      point: item.readings[i],
                      previous: _previousNumeric(item.readings, i),
                    ),
                  ],
                ],
              ),
            ),
          ],

          if (item.trailingNote != null && item.trailingNote!.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              item.trailingNote!,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
                height: 1.35,
              ),
            ),
          ],
        ],
      ),
    );
  }

  double? _previousNumeric(List<ParsedReadingPoint> list, int index) {
    for (var i = index - 1; i >= 0; i--) {
      if (list[i].hasValue) return list[i].value;
    }
    return null;
  }
}

class _TogglePill extends StatelessWidget {
  final String label;
  final bool selected;
  final VoidCallback onTap;

  const _TogglePill({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return InkWell(
      borderRadius: BorderRadius.circular(999),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(
          color: selected ? colors.primary : Colors.transparent,
          borderRadius: BorderRadius.circular(999),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 11,
            fontWeight: FontWeight.w700,
            color: selected ? colors.onPrimary : colors.onSurfaceVariant,
          ),
        ),
      ),
    );
  }
}

class _StepChip extends StatelessWidget {
  final ParsedReadingPoint point;
  final double? previous;

  const _StepChip({required this.point, required this.previous});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final hasPrev = point.hasValue && previous != null;
    final deltaText = !point.hasValue
        ? 'No data'
        : hasPrev
        ? _formatDelta(point.value! - previous!, null)
        : 'Start';

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 6),
      decoration: BoxDecoration(
        color: colors.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: colors.outlineVariant.withValues(alpha: 0.7),
        ),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            point.label,
            style: theme.textTheme.labelSmall?.copyWith(
              color: colors.onSurfaceVariant,
              fontSize: 10,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 1),
          Text(
            point.hasValue ? _formatCompactValue(point.value!) : '—',
            style: theme.textTheme.labelLarge?.copyWith(
              color: colors.onSurface,
              fontWeight: FontWeight.w800,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          Text(
            deltaText,
            style: theme.textTheme.labelSmall?.copyWith(
              color: colors.onSurfaceVariant,
              fontSize: 9.5,
              fontWeight: FontWeight.w600,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ),
    );
  }
}

class _TrendTableRow extends StatelessWidget {
  final ParsedReadingPoint point;
  final double? previous;

  const _TrendTableRow({required this.point, required this.previous});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final deltaText = !point.hasValue
        ? '—'
        : previous == null
        ? 'Baseline'
        : _formatDelta(point.value! - previous!, null);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      child: Row(
        children: [
          Expanded(
            flex: 3,
            child: Text(
              point.date ?? point.label,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurface,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          Expanded(
            flex: 2,
            child: Text(
              point.hasValue ? _formatCompactValue(point.value!) : 'Unavailable',
              textAlign: TextAlign.right,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurface,
                fontWeight: FontWeight.w800,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ),
          Expanded(
            flex: 2,
            child: Text(
              deltaText,
              textAlign: TextAlign.right,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _MetricLineChartPainter extends CustomPainter {
  final List<ParsedReadingPoint> readings;
  final Color accentColor;
  final Color gridColor;
  final Color labelColor;
  final Color mutedColor;
  final double? targetValue;
  final String? targetLabel;

  _MetricLineChartPainter({
    required this.readings,
    required this.accentColor,
    required this.gridColor,
    required this.labelColor,
    required this.mutedColor,
    this.targetValue,
    this.targetLabel,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final numeric = readings.where((r) => r.hasValue).toList(growable: false);
    if (numeric.length < 2) return;

    const topPad = 22.0;
    const bottomPad = 14.0;
    final chartH = size.height - topPad - bottomPad;
    final segW = size.width / numeric.length;

    final values = [
      for (final r in numeric) r.value!,
      ?targetValue,
    ];
    final minVal = values.reduce(math.min);
    final maxVal = values.reduce(math.max);
    final span = (maxVal - minVal) == 0 ? 10.0 : (maxVal - minVal);
    final paddedMin = minVal - span * 0.14;
    final paddedMax = maxVal + span * 0.14;
    final range = paddedMax - paddedMin;

    double yFor(double v) => topPad + chartH * (1 - ((v - paddedMin) / range));
    double xFor(int idx) => segW * idx + segW / 2;

    // Subtle horizontal guide lines
    final gridPaint = Paint()
      ..color = gridColor
      ..strokeWidth = 0.8;
    for (final frac in [0.0, 0.5, 1.0]) {
      final y = topPad + chartH * frac;
      canvas.drawLine(Offset(0, y), Offset(size.width, y), gridPaint);
    }

    // Optional dashed reference line (strictly when stated in backend text)
    if (targetValue != null) {
      final ty = yFor(targetValue!);
      final dashPaint = Paint()
        ..color = mutedColor.withValues(alpha: 0.75)
        ..strokeWidth = 1.2;
      const dashW = 5.0;
      const gap = 4.0;
      for (var x = 0.0; x < size.width; x += dashW + gap) {
        canvas.drawLine(
          Offset(x, ty),
          Offset(math.min(x + dashW, size.width), ty),
          dashPaint,
        );
      }
      if (targetLabel != null) {
        final tp = TextPainter(
          text: TextSpan(
            text: 'Ref $targetLabel',
            style: TextStyle(
              fontSize: 9.5,
              color: mutedColor,
              fontWeight: FontWeight.w600,
            ),
          ),
          textDirection: TextDirection.ltr,
        )..layout();
        tp.paint(canvas, Offset(2, math.max(0, ty - 12)));
      }
    }

    final points = [
      for (var i = 0; i < numeric.length; i++)
        Offset(xFor(i), yFor(numeric[i].value!)),
    ];
    final linePath = Path()..moveTo(points.first.dx, points.first.dy);
    for (var i = 1; i < points.length; i++) {
      final prev = points[i - 1];
      final curr = points[i];
      final midX = (prev.dx + curr.dx) / 2;
      linePath.cubicTo(midX, prev.dy, midX, curr.dy, curr.dx, curr.dy);
    }

    final fillPath = Path.from(linePath)
      ..lineTo(points.last.dx, topPad + chartH)
      ..lineTo(points.first.dx, topPad + chartH)
      ..close();

    canvas.drawPath(
      fillPath,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            accentColor.withValues(alpha: 0.24),
            accentColor.withValues(alpha: 0.02),
          ],
        ).createShader(Rect.fromLTWH(0, 0, size.width, size.height)),
    );

    canvas.drawPath(
      linePath,
      Paint()
        ..color = accentColor
        ..strokeWidth = 2.6
        ..style = PaintingStyle.stroke
        ..strokeCap = StrokeCap.round
        ..strokeJoin = StrokeJoin.round,
    );

    // Draw dots & non-clipped numeric labels
    for (var i = 0; i < points.length; i++) {
      final p = points[i];
      final isLatest = i == points.length - 1;
      if (isLatest) {
        canvas.drawCircle(
          p,
          8,
          Paint()..color = accentColor.withValues(alpha: 0.22),
        );
      }
      canvas.drawCircle(p, isLatest ? 5 : 4, Paint()..color = accentColor);
      canvas.drawCircle(
        p,
        isLatest ? 2.4 : 2,
        Paint()..color = Colors.white,
      );

      final valLabel = _formatCompactValue(numeric[i].value!);
      final tp = TextPainter(
        text: TextSpan(
          text: valLabel,
          style: TextStyle(
            fontSize: isLatest ? 11 : 10,
            fontWeight: isLatest ? FontWeight.w800 : FontWeight.w600,
            color: isLatest ? accentColor : labelColor,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(
        canvas,
        Offset(
          (p.dx - tp.width / 2).clamp(0, size.width - tp.width),
          math.max(0, p.dy - tp.height - 6),
        ),
      );
    }
  }

  @override
  bool shouldRepaint(covariant _MetricLineChartPainter oldDelegate) =>
      oldDelegate.readings != readings ||
      oldDelegate.accentColor != accentColor ||
      oldDelegate.targetValue != targetValue;
}

/// Compact, strictly factual consolidation card rendered beneath charts so
/// users get a scannable overview without repeating raw arrow-chain walls.
class _ConsolidatedSummaryCard extends StatelessWidget {
  final List<ParsedMetricItem> trends;
  final List<ParsedComparisonItem> comparisons;
  final List<ParsedSnapshotReading> snapshots;

  const _ConsolidatedSummaryCard({
    required this.trends,
    required this.comparisons,
    required this.snapshots,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;

    final decreased = <String>[];
    final increased = <String>[];
    final unchanged = <String>[];
    String? headerMeta;
    var hasVaried = false;

    if (trends.isNotEmpty) {
      final firstPts = trends.first.numericReadings;
      if (firstPts.length >= 2) {
        final start = firstPts.first.date ?? firstPts.first.label;
        final end = firstPts.last.date ?? firstPts.last.label;
        headerMeta = '${firstPts.length} reports · $start → $end';
      }
      for (final t in trends) {
        final pts = t.numericReadings;
        if (pts.length < 2) continue;
        final fromV = pts.first.value!;
        final toV = pts.last.value!;
        final diff = toV - fromV;
        final unitSuffix = t.isRatio || t.unit == null ? '' : ' ${t.unit}';
        final entry =
            '${t.name} (${_formatCompactValue(fromV)} → ${_formatCompactValue(toV)}$unitSuffix)';
        if (diff.abs() < 0.0001) {
          unchanged.add(t.name);
        } else if (diff < 0) {
          decreased.add(entry);
        } else {
          increased.add(entry);
        }
        if (_describeTrendPattern(pts).startsWith('Up & down')) {
          hasVaried = true;
        }
      }
    } else if (comparisons.isNotEmpty) {
      final withDates = comparisons.firstWhere(
        (c) => c.fromDate != null && c.toDate != null,
        orElse: () => comparisons.first,
      );
      if (withDates.fromDate != null && withDates.toDate != null) {
        headerMeta = '${withDates.fromDate} → ${withDates.toDate}';
      }
      for (final c in comparisons) {
        final unitSuffix = c.isRatio || c.unit == null ? '' : ' ${c.unit}';
        final entry = c.fromValue != null
            ? '${c.name} (${_formatCompactValue(c.fromValue!)} → ${_formatCompactValue(c.toValue)}$unitSuffix)'
            : '${c.name} (${_formatCompactValue(c.toValue)}$unitSuffix)';
        if (c.direction == 'down') {
          decreased.add(entry);
        } else if (c.direction == 'up') {
          increased.add(entry);
        } else {
          unchanged.add(c.name);
        }
      }
    } else if (snapshots.isNotEmpty) {
      final measuredCount = snapshots.where((s) => !s.isRatio).length;
      final ratioCount = snapshots.where((s) => s.isRatio).length;
      final withDate = snapshots.firstWhere(
        (s) => s.date != null,
        orElse: () => snapshots.first,
      );
      final parts = <String>[
        '$measuredCount measured',
        if (ratioCount > 0) '$ratioCount ${ratioCount == 1 ? 'ratio' : 'ratios'}',
        if (withDate.date != null) withDate.date!,
      ];
      headerMeta = parts.join(' · ');
    }

    final hasGroups =
        decreased.isNotEmpty || increased.isNotEmpty || unchanged.isNotEmpty;
    if (!hasGroups && headerMeta == null) return const SizedBox.shrink();

    Widget buildRow(IconData icon, String label, List<String> items) {
      return Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 2, right: 6),
              child: Icon(icon, size: 14, color: colors.primary),
            ),
            Expanded(
              child: Text.rich(
                TextSpan(
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: colors.onSurface,
                    height: 1.4,
                  ),
                  children: [
                    TextSpan(
                      text: '$label (${items.length}): ',
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                    TextSpan(text: items.join(', ')),
                  ],
                ),
              ),
            ),
          ],
        ),
      );
    }

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHighest.withValues(
          alpha: isDark ? 0.38 : 0.48,
        ),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: colors.outlineVariant.withValues(alpha: 0.7),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                Icons.summarize_outlined,
                size: 15,
                color: colors.primary,
              ),
              const SizedBox(width: 6),
              Text(
                'Summary',
                style: theme.textTheme.labelMedium?.copyWith(
                  fontWeight: FontWeight.w800,
                  color: colors.onSurface,
                ),
              ),
              if (headerMeta != null) ...[
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    headerMeta,
                    textAlign: TextAlign.right,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.labelSmall?.copyWith(
                      color: colors.onSurfaceVariant,
                      fontSize: 10.5,
                    ),
                  ),
                ),
              ],
            ],
          ),
          if (decreased.isNotEmpty)
            buildRow(Icons.south_east_rounded, 'Went down', decreased),
          if (increased.isNotEmpty)
            buildRow(Icons.north_east_rounded, 'Went up', increased),
          if (unchanged.isNotEmpty)
            buildRow(Icons.horizontal_rule_rounded, 'No change', unchanged),
          if (hasVaried)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                'Some values moved up and down between reports.',
                style: theme.textTheme.labelSmall?.copyWith(
                  color: colors.onSurfaceVariant,
                  fontSize: 10.5,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

Future<void> _showMetricDetailSheet(
  BuildContext context, {
  required String title,
  required String valueText,
  String? unit,
  String? date,
  String? fromValueText,
  String? fromDate,
  String? deltaLabel,
  String? direction,
  String? referenceText,
  String? statusText,
  bool isCritical = false,
  List<ParsedReadingPoint> history = const [],
}) {
  final theme = Theme.of(context);
  final colors = theme.colorScheme;
  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    builder: (sheetCtx) => SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    title,
                    style: theme.textTheme.titleMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                      color: isCritical ? colors.error : colors.onSurface,
                    ),
                  ),
                ),
                if (isCritical) const _CriticalBadge(),
              ],
            ),
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color: colors.surfaceContainerHighest.withValues(alpha: 0.55),
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: colors.outlineVariant),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Latest value',
                    style: theme.textTheme.labelSmall?.copyWith(
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    '$valueText${unit == null ? '' : ' $unit'}',
                    style: theme.textTheme.headlineSmall?.copyWith(
                      fontWeight: FontWeight.w800,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                  if (date != null) ...[
                    const SizedBox(height: 4),
                    Text(
                      'Date: $date',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                  ],
                  if (fromValueText != null) ...[
                    const SizedBox(height: 6),
                    Text(
                      'Previous: $fromValueText${unit == null ? '' : ' $unit'}${fromDate == null ? '' : ' ($fromDate)'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                  ],
                  if (deltaLabel != null && deltaLabel.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      'Change: ${direction == 'up' ? '↑ ' : direction == 'down' ? '↓ ' : ''}$deltaLabel',
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: colors.onSurface,
                      ),
                    ),
                  ],
                  if (referenceText != null && referenceText.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      'Note / range: $referenceText',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                  ],
                  if (statusText != null && statusText.isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      'Status: $statusText',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: isCritical ? colors.error : colors.onSurface,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            if (history.length >= 2) ...[
              const SizedBox(height: 14),
              Text(
                'All recorded readings (${history.length})',
                style: theme.textTheme.labelMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 6),
              for (final point in history)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        point.date ?? point.label,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurfaceVariant,
                        ),
                      ),
                      Text(
                        point.hasValue
                            ? '${_formatCompactValue(point.value!)}${unit == null ? '' : ' $unit'}'
                            : 'Unavailable',
                        style: theme.textTheme.bodySmall?.copyWith(
                          fontWeight: FontWeight.w700,
                          fontFeatures: const [FontFeature.tabularFigures()],
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ],
        ),
      ),
    ),
  );
}

Future<void> _showFullDetailsSheet(
  BuildContext context, {
  required String fullText,
  required List<ParsedMetricItem> trends,
  required List<ParsedComparisonItem> comparisons,
  required List<ParsedSnapshotReading> snapshots,
  required Map<String, List<ParsedReadingPoint>> evidenceSeries,
}) {
  final theme = Theme.of(context);
  final colors = theme.colorScheme;
  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    builder: (sheetCtx) => DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.65,
      minChildSize: 0.4,
      maxChildSize: 0.92,
      builder: (_, scrollCtrl) => ListView(
        controller: scrollCtrl,
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
        children: [
          Text(
            'Complete report details',
            style: theme.textTheme.titleMedium?.copyWith(
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 12),
          if (comparisons.isNotEmpty) ...[
            Text(
              'Comparisons',
              style: theme.textTheme.labelMedium?.copyWith(
                fontWeight: FontWeight.w700,
                color: colors.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 6),
            for (final c in comparisons)
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: Text(
                  c.name,
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                subtitle: Text(
                  [
                    if (c.fromDate != null && c.toDate != null)
                      '${c.fromDate} → ${c.toDate}',
                    if (c.fromValue != null && c.direction != 'same')
                      '${_formatCompactValue(c.fromValue!)} → ${_formatCompactValue(c.toValue)}${c.isRatio || c.unit == null ? '' : ' ${c.unit}'}'
                    else
                      '${_formatCompactValue(c.toValue)}${c.isRatio || c.unit == null ? '' : ' ${c.unit}'}',
                    if (c.patternNote != null && c.patternNote!.isNotEmpty)
                      c.patternNote!,
                  ].join(' · '),
                ),
                trailing: c.deltaLabel == null
                    ? null
                    : Text(
                        c.deltaLabel!,
                        style: theme.textTheme.labelMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
              ),
            const Divider(height: 20),
          ],
          if (snapshots.isNotEmpty) ...[
            Text(
              'Readings',
              style: theme.textTheme.labelMedium?.copyWith(
                fontWeight: FontWeight.w700,
                color: colors.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 6),
            for (final s in snapshots)
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: Text(
                  s.name,
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                subtitle: Text(
                  [
                    if (s.date != null) s.date!,
                    if (s.referenceText != null && s.referenceText!.isNotEmpty)
                      s.referenceText!,
                  ].join(' · '),
                ),
                trailing: Text(
                  '${s.valueText}${s.isRatio || s.unit == null ? '' : ' ${s.unit}'}',
                  style: theme.textTheme.labelMedium?.copyWith(
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
            const Divider(height: 20),
          ],
          if (evidenceSeries.isNotEmpty && trends.isEmpty && comparisons.isEmpty) ...[
            Text(
              'Verified readings (${evidenceSeries.values.fold<int>(0, (a, b) => a + b.length)})',
              style: theme.textTheme.labelMedium?.copyWith(
                fontWeight: FontWeight.w700,
                color: colors.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 6),
            for (final entry in evidenceSeries.entries)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _humanizeParamId(entry.key),
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    for (final pt in entry.value)
                      Text(
                        '  ${pt.date ?? pt.label}: ${_formatCompactValue(pt.value!)}${(_knownMetricMeta[entry.key]?.unit) == null ? '' : ' ${_knownMetricMeta[entry.key]!.unit}'}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurfaceVariant,
                        ),
                      ),
                  ],
                ),
              ),
            const Divider(height: 20),
          ],
          Text(
            'Full answer',
            style: theme.textTheme.labelMedium?.copyWith(
              fontWeight: FontWeight.w700,
              color: colors.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 6),
          SelectableText(
            fullText,
            style: theme.textTheme.bodyMedium?.copyWith(height: 1.5),
          ),
        ],
      ),
    ),
  );
}
