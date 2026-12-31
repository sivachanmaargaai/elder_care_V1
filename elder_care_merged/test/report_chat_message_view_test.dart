import 'package:elder_care/app/theme/app_theme.dart';
import 'package:elder_care/features/records/presentation/widgets/report_chat_message_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const _sampleReply = '''
These are synthetic software-test results, not clinical findings. The reports list these readings:

- **Total cholesterol:** 252.0 mg/dL in Report 1 (2026-10-05), 224.0 in Report 2 and 231.0 in Report 3 (both 2026-12-10), and 174.0 in Report 4 (2026-12-11). Report 4 is classified “Desirable.”
- **LDL cholesterol:** 177.0, 133.0, and 153.0 mg/dL in Reports 1–3, then 103.0 in Report 4. The latest is “Above Desirable”; the configured desirable range is <100 mg/dL.
- **HDL cholesterol:** 36.0, 33.0, and 44.0 mg/dL in Reports 1–3, then 47.0 in Report 4. The latest is “Acceptable.”
- **Triglycerides:** 210.0, 289.0, and 172.0 mg/dL in Reports 1–3, then 118.0 in Report 4. The latest is “Normal.”
- **Non-HDL cholesterol:** 216.0, 191.0, and 187.0 mg/dL in Reports 1–3, then 127.0 in Report 4. The latest is “Desirable.”

*Values are in mg/dL. Ratios have no units.*
''';

const _sixMonthTrendReply =
    '• **Triglycerides** (mg/dL) Jun 24, 2026 — 232 → Jul 24, 2026 — 221 → Aug 24, 2026 — 236 → Sep 24, 2026 — 209 → Oct 24, 2026 — 214 → Nov 24, 2026 — 198';

const _snapshotReply = '''
**Reported readings for Oct 24, 2026**
- **Total Cholesterol** — 242 mg/dL
- **LDL Cholesterol** — 158 mg/dL
- **HDL Cholesterol** — 41 mg/dL
- **Triglycerides** — 214 mg/dL
- **Non-HDL Cholesterol** — 201 mg/dL
- **TC/HDL Ratio** — 5.9
- **LDL/HDL Ratio** — 3.9
''';

const _comparisonReply = '''
Here is what changed in your results from October 24, 2026 to November 24, 2026.

- **Total Cholesterol:** went down from 242 to 228 mg/dL.
- **HDL Cholesterol:** went up from 41 to 45 mg/dL.
- **TC/HDL Ratio:** stayed the same at 5.1.

One change alone does not show the full picture.
''';

void main() {
  test(
    'parseReportReply helper remains compatible for legacy parsing callers',
    () {
      final parsed = parseReportReply(_sampleReply);
      expect(parsed.hasStructuredMetrics, isTrue);
      expect(parsed.isSyntheticNotice, isTrue);
      expect(parsed.metrics.length, 5);
    },
  );

  test('parseArrowTrendChain parses 6-month sequence and unavailable gaps', () {
    final parsed = parseReportReply(_sixMonthTrendReply);
    expect(parsed.hasTrendCharts, isTrue);
    final item = parsed.metrics.single;
    expect(item.name, 'Triglycerides');
    expect(item.unit, 'mg/dL');
    expect(item.isRatio, isFalse);
    expect(item.readings.length, 6);
    expect(item.readings.first.label, 'Jun 24');
    expect(item.readings.first.value, 232);
    expect(item.readings.last.label, 'Nov 24');
    expect(item.readings.last.value, 198);

    final withGap = parseArrowTrendChain(
      '(mg/dL) Jun 24, 2026 — 232 → Jul 24, 2026 — unavailable → Aug 24, 2026 — 236',
    );
    expect(withGap, isNotNull);
    expect(withGap!.points.length, 3);
    expect(withGap.points[1].unavailable, isTrue);
  });

  testWidgets(
    'ReportChatRichContent renders Markdown subset without charts when showCharts=false',
    (tester) async {
      for (final dark in [false, true]) {
        await tester.pumpWidget(
          MaterialApp(
            theme: dark ? AppTheme.darkTheme : AppTheme.lightTheme,
            home: const Scaffold(
              body: SingleChildScrollView(
                padding: EdgeInsets.all(16),
                child: ReportChatRichContent(text: _sampleReply),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.textContaining('Total cholesterol:'), findsOneWidget);
        expect(find.textContaining('LDL cholesterol:'), findsOneWidget);
        expect(
          find.text('Values are in mg/dL. Ratios have no units.'),
          findsOneWidget,
        );
        expect(find.textContaining('**'), findsNothing);
        expect(find.textContaining('*Values'), findsNothing);
        expect(
          find.descendant(
            of: find.byType(ReportChatRichContent),
            matching: find.byType(CustomPaint),
          ),
          findsNothing,
        );
        expect(tester.takeException(), isNull);
      }
    },
  );

  testWidgets(
    '6-month arrow trend renders chart, net delta, pattern badge, step flow, and Chart/List toggle',
    (tester) async {
      for (final width in [360.0, 620.0]) {
        tester.view.physicalSize = Size(width, 900);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.darkTheme,
            home: Scaffold(
              body: SingleChildScrollView(
                padding: const EdgeInsets.all(16),
                child: ReportChatRichContent(
                  key: ValueKey(width),
                  text: _sixMonthTrendReply,
                  showCharts: true,
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('Triglycerides (mg/dL)'), findsOneWidget);
        expect(find.text('↓ −34 mg/dL'), findsOneWidget);
        expect(find.text('Up & down (2↑ · 3↓)'), findsOneWidget);
        expect(
          find.descendant(
            of: find.byType(ReportChatRichContent),
            matching: find.byType(CustomPaint),
          ),
          findsOneWidget,
        );
        expect(find.byType(ActionChip), findsNothing);

        // Toggle to List table view and verify exact rows render.
        await tester.tap(find.text('List'));
        await tester.pumpAndSettle();
        expect(find.text('Jun 24, 2026'), findsOneWidget);
        expect(find.text('Nov 24, 2026'), findsOneWidget);
        expect(tester.takeException(), isNull);
      }
    },
  );

  testWidgets(
    'Single-date 7-reading snapshot separates measured mg/dL values from unitless ratios',
    (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: _snapshotReply,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Reported readings for Oct 24, 2026'), findsOneWidget);
      expect(find.text('7 readings'), findsOneWidget);
      expect(find.text('Calculated ratios (no units)'), findsOneWidget);
      expect(find.text('242'), findsOneWidget);
      expect(find.text('5.9'), findsOneWidget);
      // No chart for single-date snapshot.
      expect(
        find.descendant(
          of: find.byType(ReportChatRichContent),
          matching: find.byType(CustomPaint),
        ),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Comparison bullets render Old -> New cards; short 1-3 line reply stays plain text',
    (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: _comparisonReply,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Total Cholesterol'), findsOneWidget);
      expect(find.text('↓ −14 mg/dL'), findsOneWidget);
      expect(find.text('↑ +4 mg/dL'), findsOneWidget);
      expect(find.text('No change'), findsOneWidget);
      expect(tester.takeException(), isNull);

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: const Scaffold(
            body: ReportChatRichContent(
              text: 'Your latest LDL is 103 mg/dL on 2026-12-11.',
              showCharts: true,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(
        find.descendant(
          of: find.byType(ReportChatRichContent),
          matching: find.byType(CustomPaint),
        ),
        findsNothing,
      );
      expect(find.textContaining('readings'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  test('isExplicitCriticalStatus matches strictly critical/very high/very low without negations or false positives', () {
    expect(isExplicitCriticalStatus('Critical'), isTrue);
    expect(isExplicitCriticalStatus('very high'), isTrue);
    expect(isExplicitCriticalStatus('Very Low'), isTrue);
    expect(isExplicitCriticalStatus('not critical'), isFalse);
    expect(isExplicitCriticalStatus('No critical findings'), isFalse);
    expect(isExplicitCriticalStatus('High'), isFalse);
    expect(isExplicitCriticalStatus('Low'), isFalse);
    expect(isExplicitCriticalStatus('Above Desirable'), isFalse);
    expect(isExplicitCriticalStatus('Normal'), isFalse);
    expect(isExplicitCriticalStatus(null), isFalse);
  });

  testWidgets(
    'Only the specific critical card/tile turns red while normal/high/bare tiles stay default',
    (tester) async {
      const mixedSnapshot = '''
**Reported readings for Nov 24, 2026**
- **Triglycerides** — 540 mg/dL (very high)
- **LDL Cholesterol** — 158 mg/dL (high)
- **HDL Cholesterol** — 42 mg/dL (normal)
- **Total Cholesterol** — 242 mg/dL
''';
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: mixedSnapshot,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Strictly 1 Critical badge — only Triglycerides (very high), NOT high/normal/bare.
      expect(find.text('Critical'), findsOneWidget);
      expect(tester.takeException(), isNull);

      const criticalTrend =
          '• **Triglycerides** (mg/dL) Oct 24, 2026 — 410 → Nov 24, 2026 — 540 (very high)';
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: criticalTrend,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Critical'), findsOneWidget);
      expect(tester.takeException(), isNull);

      const normalTrend =
          '• **LDL/HDL Ratio** Jun 24, 2026 — 4.5 → Nov 24, 2026 — 3.5';
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: normalTrend,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Critical'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Unbolded v2 comparison reply renders uniform comparison cards and exact AI text underneath',
    (tester) async {
      const v2Comparison = '''
Your first report was June 24, 2026, and your latest was November 24, 2026:
- Total cholesterol went down from 254 to 231
- LDL went down from 170 to 149
- HDL went up from 38 to 42
- Triglycerides went down from 232 to 198
- Non-HDL cholesterol went down from 216 to 189
- Total cholesterol/HDL ratio went down from 6.7 to 5.5
- LDL/HDL ratio went down from 4.5 to 3.5

Values are in mg/dL. Ratios have no units.
''';
      final evidence = [
        {'path': '/facts/total_cholesterol/2026-06-24', 'value': {'parameter': 'total_cholesterol', 'date': '2026-06-24', 'value': 254.0}},
        {'path': '/facts/total_cholesterol/2026-11-24', 'value': {'parameter': 'total_cholesterol', 'date': '2026-11-24', 'value': 231.0}},
        {'path': '/facts/ldl_cholesterol/2026-06-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-06-24', 'value': 170.0}},
        {'path': '/facts/ldl_cholesterol/2026-11-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-11-24', 'value': 149.0}},
        {'path': '/facts/total_cholesterol_hdl_ratio/2026-06-24', 'value': {'parameter': 'total_cholesterol_hdl_ratio', 'date': '2026-06-24', 'value': 6.7}},
        {'path': '/facts/total_cholesterol_hdl_ratio/2026-11-24', 'value': {'parameter': 'total_cholesterol_hdl_ratio', 'date': '2026-11-24', 'value': 5.5}},
      ];

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: Scaffold(
            body: SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: v2Comparison,
                evidence: evidence,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Uniform comparison cards for ALL 7 metrics (no mixed circle gauges or slope sparklines)
      expect(find.text('Visual gauges'), findsNothing);
      expect(find.text('↓ −23 mg/dL'), findsOneWidget);
      expect(find.text('↓ −21 mg/dL'), findsOneWidget);
      expect(find.text('↑ +4 mg/dL'), findsOneWidget);
      expect(find.text('↓ −1.2'), findsOneWidget);
      expect(find.text('Jun 24, 2026 → Nov 24, 2026'), findsWidgets);
      // Exact AI explanation text preserved underneath charts
      expect(find.text('Your first report was June 24, 2026, and your latest was November 24, 2026:'), findsOneWidget);
      expect(find.text('Values are in mg/dL. Ratios have no units.'), findsOneWidget);
      expect(find.text('View complete details'), findsOneWidget);

      await tester.ensureVisible(find.text('View complete details'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('View complete details'));
      await tester.pumpAndSettle();
      expect(find.text('Complete report details'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.text('Full answer'),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      expect(find.text('Full answer'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Multi-date evidence triggers smooth line trend chart with exact AI prose underneath',
    (tester) async {
      final trendEvidence = [
        {'path': '/facts/ldl_cholesterol/2026-06-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-06-24', 'value': 170.0}},
        {'path': '/facts/ldl_cholesterol/2026-08-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-08-24', 'value': 162.0}},
        {'path': '/facts/ldl_cholesterol/2026-10-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-10-24', 'value': 158.0}},
        {'path': '/facts/ldl_cholesterol/2026-11-24', 'value': {'parameter': 'ldl_cholesterol', 'date': '2026-11-24', 'value': 149.0}},
      ];

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme,
          home: Scaffold(
            body: SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: 'Your LDL went down overall from June to November.',
                evidence: trendEvidence,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('LDL Cholesterol (mg/dL)'), findsOneWidget);
      expect(find.text('Your LDL went down overall from June to November.'), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(ReportChatRichContent),
          matching: find.byType(CustomPaint),
        ),
        findsOneWidget,
      );
      await tester.tap(find.text('List'));
      await tester.pumpAndSettle();
      expect(find.text('Jun 24, 2026'), findsOneWidget);
      expect(find.text('Nov 24, 2026'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Unbolded snapshot renders uniform box grid for all readings plus exact AI text underneath',
    (tester) async {
      const v2Snapshot = '''
Here are your latest results from November 24, 2026:
- Total cholesterol: 231 (High, should be below 200)
- LDL: 149 (High, should be below 100)
- HDL: 42 (Acceptable, should be at least 40)
- TC/HDL ratio: 5.5
- LDL/HDL ratio: 3.5

Values are in mg/dL. Ratios have no units.
''';
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: v2Snapshot,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('5 readings'), findsOneWidget);
      expect(find.text('Calculated ratios (no units)'), findsOneWidget);
      expect(find.text('Visual gauges'), findsNothing);
      expect(find.text('Here are your latest results from November 24, 2026:'), findsOneWidget);
      expect(find.text('View complete details'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Multi-metric 3+ date evidence uses consistent line chart cards for ALL parameters (no mixing)',
    (tester) async {
      final dates = ['2026-06-24', '2026-08-24', '2026-11-24'];
      final seriesData = <String, List<double>>{
        'total_cholesterol': [254, 240, 231],
        'ldl_cholesterol': [170, 160, 149],
        'hdl_cholesterol': [38, 40, 42],
        'triglycerides': [232, 220, 198],
        'total_cholesterol_hdl_ratio': [6.7, 6.0, 5.5],
        'ldl_hdl_ratio': [4.5, 4.0, 3.5],
      };
      final multiEvidence = [
        for (final entry in seriesData.entries)
          for (var i = 0; i < dates.length; i++)
            {
              'path': '/facts/${entry.key}/${dates[i]}',
              'value': {
                'parameter': entry.key,
                'date': dates[i],
                'value': entry.value[i],
              },
            },
      ];

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: Scaffold(
            body: SingleChildScrollView(
              padding: const EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: 'Here is how your lipid panel changed over time.',
                evidence: multiEvidence,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // ALL 6 metrics use the exact same Trend Line Chart pattern — zero mixing.
      expect(find.text('Total Cholesterol (mg/dL)'), findsOneWidget);
      expect(find.text('LDL Cholesterol (mg/dL)'), findsOneWidget);
      expect(find.text('HDL Cholesterol (mg/dL)'), findsOneWidget);
      expect(find.text('Triglycerides (mg/dL)'), findsOneWidget);
      expect(find.text('TC/HDL Ratio'), findsOneWidget);
      expect(find.text('LDL/HDL Ratio'), findsOneWidget);
      expect(find.text('Visual gauges'), findsNothing);
      expect(find.text('Here is how your lipid panel changed over time.'), findsOneWidget);
      expect(find.text('Summary'), findsOneWidget);
      expect(find.textContaining('Went down (5):'), findsOneWidget);
      expect(find.textContaining('Went up (1):'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Multi-metric arrow-chain reply shows compact Summary card instead of repeating raw bullet chains',
    (tester) async {
      const rawChain = '''
- **Total Cholesterol** (mg/dL) Jun 24, 2026 — 254 → Jul 24, 2026 — 247 → Aug 24, 2026 — 251 → Sep 24, 2026 — 239 (varied between tests)
- **HDL Cholesterol** (mg/dL) Jun 24, 2026 — 38 → Jul 24, 2026 — 39 → Aug 24, 2026 — 38 → Sep 24, 2026 — 40 (varied between tests)

These are the recorded values. A clinician can interpret them in context.
''';
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.darkTheme,
          home: const Scaffold(
            body: SingleChildScrollView(
              padding: EdgeInsets.all(16),
              child: ReportChatRichContent(
                text: rawChain,
                showCharts: true,
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Summary'), findsOneWidget);
      expect(find.textContaining('Went down (1):'), findsOneWidget);
      expect(find.textContaining('Went up (1):'), findsOneWidget);
      expect(find.text('Some values moved up and down between reports.'), findsOneWidget);
      expect(find.text('These are the recorded values. A clinician can interpret them in context.'), findsOneWidget);
      // Raw verbose arrow chain must NOT repeat under the charts.
      expect(find.textContaining('Jun 24, 2026 — 254 → Jul 24, 2026 — 247'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
}
