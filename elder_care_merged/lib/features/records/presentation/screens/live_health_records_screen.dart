import 'package:flutter/material.dart';
import '../../../../app/theme/app_colors.dart';
import '../../../../shared/widgets/app_bottom_navigation.dart';
import '../../../../shared/widgets/profile_switcher_dropdown.dart';
import '../../data/repositories/lab_report_api_repository.dart';
import '../../domain/entities/lab_report.dart';
import 'live_health_insights_screen.dart';
import 'live_lab_report_screen.dart';
import '../widgets/lab_document_preview.dart';
import '../widgets/record_page_style.dart';
import 'report_assistant_screen.dart';

String recordDate(DateTime value) =>
    '${value.day.toString().padLeft(2, '0')}/${value.month.toString().padLeft(2, '0')}/${value.year}';

class LiveHealthRecordsScreen extends StatefulWidget {
  final LabReportApiRepository repository;
  const LiveHealthRecordsScreen({super.key, required this.repository});
  @override
  State<LiveHealthRecordsScreen> createState() =>
      _LiveHealthRecordsScreenState();
}

class _LiveHealthRecordsScreenState extends State<LiveHealthRecordsScreen> {
  final _searchController = TextEditingController();
  List<PatientChoice> _patients = [];
  List<SavedLabRecord> _records = [];
  String? _patientId;
  String? _category;
  String _order = 'All';
  String _search = '';
  String? _error;
  bool _loading = true;
  int _revision = 0;
  bool _loadedOnce = false;
  bool _openingUpload = false;
  Future<void>? _pendingLoad;

  PatientChoice? get _selectedPatient {
    for (final patient in _patients) {
      if (patient.id == _patientId) return patient;
    }
    return null;
  }

  void _openInsights(PatientChoice patient) {
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => LiveHealthInsightsScreen(
          repository: widget.repository,
          patient: patient,
        ),
      ),
    );
  }

  void _openAssistant() {
    final target = _selectedPatient ?? _patients.firstOrNull;
    if (target == null) {
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          const SnackBar(
            content: Text(
              'Add or select a family member first to ask about lab reports.',
            ),
          ),
        );
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ReportAssistantScreen(
          repository: widget.repository,
          initialPatient: target,
          patients: _patients,
        ),
      ),
    );
  }

  @override
  void initState() {
    super.initState();
    widget.repository.activePatientId.addListener(_refreshSelectedProfile);
    widget.repository.profilesRevision.addListener(_refreshSelectedProfile);
    _load();
  }

  @override
  void dispose() {
    widget.repository.activePatientId.removeListener(_refreshSelectedProfile);
    widget.repository.profilesRevision.removeListener(_refreshSelectedProfile);
    _searchController.dispose();
    super.dispose();
  }

  Future<void> _load({bool forceRefresh = false}) {
    final operation = _loadData(forceRefresh: forceRefresh);
    _pendingLoad = operation;
    return operation;
  }

  Future<void> _loadData({required bool forceRefresh}) async {
    final revision = ++_revision;
    final repository = widget.repository;
    setState(() {
      _loading = true;
      _error = null;
      if (repository.activePatientId.value != null &&
          _patientId != repository.activePatientId.value) {
        _records = [];
        _patientId = repository.activePatientId.value;
        _loadedOnce = false;
      }
    });
    try {
      final patients = await repository.fetchPatients(
        forceRefresh: forceRefresh,
      );
      if (!mounted || revision != _revision) return;
      final selected = repository.selectedPatient(patients);
      setState(() {
        _patients = patients;
        if (_patientId != selected?.id) {
          _records = [];
          _loadedOnce = false;
        }
        _patientId = selected?.id;
      });
      final records = selected == null
          ? <SavedLabRecord>[]
          : await repository.fetchPatientRecords(selected);
      if (!mounted || revision != _revision) return;
      setState(() {
        _records = records;
        _loadedOnce = true;
      });
    } catch (error) {
      if (mounted && revision == _revision) {
        setState(() => _error = labErrorMessage(error));
      }
    } finally {
      if (mounted && revision == _revision) {
        setState(() => _loading = false);
      }
    }
  }

  void _refreshSelectedProfile() {
    if (!mounted || widget.repository.auth.session == null) return;
    _load();
  }

  Future<void> _upload() async {
    if (_openingUpload) return;
    final revision = widget.repository.recordsRevision;
    setState(() => _openingUpload = true);
    try {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => LiveLabReportScreen(
            repository: widget.repository,
            initialPatientId: _patientId,
          ),
        ),
      );
      if (mounted && revision != widget.repository.recordsRevision) {
        // A refresh started before the save may contain an older snapshot.
        // Let it finish, then read the saved state rather than reusing it.
        await _pendingLoad;
        if (mounted) await _load();
      }
    } finally {
      if (mounted) setState(() => _openingUpload = false);
    }
  }

  Future<void> _viewOriginalDocument(SavedLabRecord record) async {
    final messenger = ScaffoldMessenger.of(context);
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(const SnackBar(content: Text('Loading original document…')));
    try {
      final bytes = await widget.repository.fetchReportFileBytes(record.id);
      if (!mounted) return;
      messenger.hideCurrentSnackBar();
      final doc = LabDocument(name: record.filename, bytes: bytes);
      await Navigator.of(context).push<void>(
        MaterialPageRoute(
          builder: (_) => Scaffold(
            appBar: AppBar(title: Text(record.title)),
            body: SafeArea(child: LabDocumentPreview(document: doc)),
          ),
        ),
      );
    } catch (error) {
      if (!mounted) return;
      messenger
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(labErrorMessage(error))));
    }
  }

  Future<void> _editRecordDialog(
    BuildContext sheetContext,
    SavedLabRecord record,
  ) async {
    final titleCtrl = TextEditingController(text: record.title);
    final hospitalCtrl = TextEditingController(text: record.hospital);
    final dateCtrl = TextEditingController(
      text: record.reportDate?.toIso8601String().split('T').first ?? '',
    );
    var selectedType = switch (record.categoryLabel) {
      'Prescriptions' => 'prescription',
      'Scans & X-rays' => 'scan',
      'Other' => 'other',
      _ => record.reportType.isEmpty ? 'blood' : record.reportType,
    };
    final allowedTypes = const {
      'blood': 'Lab Report',
      'prescription': 'Prescription',
      'scan': 'Scan / X-ray',
      'other': 'Other',
    };
    if (!allowedTypes.containsKey(selectedType)) {
      selectedType = 'blood';
    }

    final saved = await showDialog<bool>(
      context: sheetContext,
      builder: (dialogCtx) => StatefulBuilder(
        builder: (ctx, setDialogState) => AlertDialog(
          title: const Text('Edit record details'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: titleCtrl,
                  decoration: const InputDecoration(labelText: 'Title'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: selectedType,
                  decoration: const InputDecoration(labelText: 'Category'),
                  items: [
                    for (final entry in allowedTypes.entries)
                      DropdownMenuItem(
                        value: entry.key,
                        child: Text(entry.value),
                      ),
                  ],
                  onChanged: (v) {
                    if (v != null) setDialogState(() => selectedType = v);
                  },
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: hospitalCtrl,
                  decoration: const InputDecoration(
                    labelText: 'Hospital / Lab',
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: dateCtrl,
                  decoration: const InputDecoration(
                    labelText: 'Report date (YYYY-MM-DD)',
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogCtx, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialogCtx, true),
              child: const Text('Save'),
            ),
          ],
        ),
      ),
    );
    if (saved != true || !mounted) return;
    final name = titleCtrl.text.trim();
    if (name.isEmpty) return;
    final dateText = dateCtrl.text.trim();
    try {
      await widget.repository.updateReportMetadata(
        record.id,
        {
          'report_name': name,
          'report_type': selectedType,
          'laboratory_name': hospitalCtrl.text.trim().isEmpty
              ? null
              : hospitalCtrl.text.trim(),
          'report_date': dateText.isEmpty ? null : dateText,
        },
        patientName: record.patientName,
      );
      if (!mounted) return;
      if (sheetContext.mounted) Navigator.pop(sheetContext);
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(const SnackBar(content: Text('Record updated.')));
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(content: Text(labErrorMessage(error))));
      }
    }
  }

  Future<void> _deleteRecordConfirm(
    BuildContext sheetContext,
    SavedLabRecord record,
  ) async {
    final confirmed = await showDialog<bool>(
      context: sheetContext,
      builder: (dialogCtx) => AlertDialog(
        title: Text('Delete "${record.title}"?'),
        content: const Text(
          'This permanently deletes this record and its original document.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogCtx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(dialogCtx).colorScheme.error,
              foregroundColor: Theme.of(dialogCtx).colorScheme.onError,
            ),
            onPressed: () => Navigator.pop(dialogCtx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    try {
      await widget.repository.deleteReport(record.id);
      if (!mounted) return;
      if (sheetContext.mounted) Navigator.pop(sheetContext);
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(const SnackBar(content: Text('Record deleted.')));
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(content: Text(labErrorMessage(error))));
      }
    }
  }

  void _showRecord(SavedLabRecord record) {
    final tests = widget.repository.fetchReportTests(record.id);
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (sheetContext) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: .8,
        maxChildSize: .95,
        builder: (_, controller) => ListView(
          controller: controller,
          padding: const EdgeInsets.all(20),
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    'Record details',
                    style: Theme.of(sheetContext).textTheme.titleLarge,
                  ),
                ),
                IconButton(
                  tooltip: 'Edit record',
                  onPressed: () => _editRecordDialog(sheetContext, record),
                  icon: const Icon(Icons.edit_outlined),
                ),
                IconButton(
                  tooltip: 'Delete record',
                  onPressed: () => _deleteRecordConfirm(sheetContext, record),
                  icon: Icon(
                    Icons.delete_outline_rounded,
                    color: Theme.of(sheetContext).colorScheme.error,
                  ),
                ),
                IconButton(
                  onPressed: () => Navigator.pop(sheetContext),
                  icon: const Icon(Icons.close),
                ),
              ],
            ),
            Text(
              record.title,
              style: Theme.of(sheetContext).textTheme.headlineSmall,
            ),
            const SizedBox(height: 12),
            Text('Category: ${record.categoryLabel}'),
            Text('Patient: ${record.patientName}'),
            if (record.notes?.isNotEmpty == true)
              Text('Notes: ${record.notes}'),
            Text(
              'Hospital: ${record.hospital.isEmpty ? 'Not provided' : record.hospital}',
            ),
            Text(
              'Report date: ${record.reportDate == null ? 'Not provided' : recordDate(record.reportDate!)}',
            ),
            Text('Uploaded: ${recordDate(record.createdAt.toLocal())}'),
            const SizedBox(height: 16),
            Card(
              child: ListTile(
                leading: Icon(
                  record.mimeType == 'application/pdf'
                      ? Icons.picture_as_pdf_outlined
                      : Icons.image_outlined,
                ),
                title: Text(record.filename),
                subtitle: const Text('Tap to view original document'),
                trailing: const Icon(Icons.open_in_new_rounded),
                onTap: () => _viewOriginalDocument(record),
              ),
            ),
            const SizedBox(height: 16),
            Text(
              'Confirmed medical data',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            FutureBuilder<List<Map<String, dynamic>>>(
              future: tests,
              builder: (context, snapshot) {
                if (snapshot.hasError) {
                  return Text(labErrorMessage(snapshot.error!));
                }
                if (!snapshot.hasData) {
                  return const Center(child: CircularProgressIndicator());
                }
                final results = snapshot.data!;
                if (results.isEmpty) {
                  return const Text(
                    'Original document only; no extracted results saved.',
                  );
                }
                return Column(
                  children: [
                    for (final result in results)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(result['test_name'] as String),
                        subtitle: Text(
                          [
                            result['value_numeric'],
                            result['value_text'],
                            result['unit'],
                          ].where((v) => v != null).join(' · '),
                        ),
                      ),
                  ],
                );
              },
            ),
          ],
        ),
      ),
    );
  }

  Widget _recordCard(SavedLabRecord record) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachBg = dark
        ? AppColors.darkPeachSurface
        : AppColors.peachSurface;
    final peachIcon = dark ? AppColors.darkPeachIcon : AppColors.peachAccent;

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: colors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: dark
              ? colors.outlineVariant
              : colors.outlineVariant.withValues(alpha: 0.75),
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: dark ? 0.2 : 0.03),
            blurRadius: 10,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => _showRecord(record),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
          child: Row(
            children: [
              Container(
                width: 48,
                height: 48,
                decoration: BoxDecoration(
                  color: peachBg,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(
                  record.mimeType == 'application/pdf'
                      ? Icons.description_outlined
                      : Icons.image_outlined,
                  color: peachIcon,
                  size: 23,
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      record.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.titleSmall?.copyWith(
                        color: colors.onSurface,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      record.hospital,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      '${record.reportDate == null ? 'Uploaded ${recordDate(record.createdAt.toLocal())}' : recordDate(record.reportDate!)} · ${record.mimeType == 'application/pdf' ? 'PDF' : 'Image'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _patientDropdown(BuildContext context) {
    return ProfileSwitcherDropdown(
      options: [
        for (final patient in _patients)
          ProfileSwitcherOption(id: patient.id, label: patient.name),
      ],
      selectedId: _patientId,
      onSelected: widget.repository.selectPatient,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final dark = theme.brightness == Brightness.dark;
    final peachIcon = dark ? AppColors.darkPeachSurface : AppColors.peachAccent;
    final memberRecords = _records
        .where((r) => _patientId != null && r.patientId == _patientId)
        .toList();
    final query = _search.toLowerCase().trim();
    final filtered =
        memberRecords.where((r) {
          final selectedCategory = _category == 'Other Records'
              ? 'Other'
              : _category;
          if (selectedCategory != null && r.categoryLabel != selectedCategory) {
            return false;
          }
          final text = '${r.title} ${r.hospital} ${r.patientName} ${r.categoryLabel}'
              .toLowerCase();
          return text.contains(query);
        }).toList()..sort(
          (a, b) => _order == 'Oldest'
              ? a.createdAt.compareTo(b.createdAt)
              : b.createdAt.compareTo(a.createdAt),
        );
    final keyboardOpen = MediaQuery.viewInsetsOf(context).bottom > 0;
    return RecordPageStyle(
      child: Scaffold(
        floatingActionButtonLocation: FloatingActionButtonLocation.centerDocked,
        floatingActionButton: keyboardOpen
            ? null
            : ReportAssistantDockButton(onPressed: _openAssistant),
        bottomNavigationBar: const AppBottomNavigation(selectedIndex: 1),
        body: SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 640),
              child: RefreshIndicator(
                onRefresh: () => _load(forceRefresh: true),
                child: ListView.builder(
                  physics: const AlwaysScrollableScrollPhysics(),
                  padding: const EdgeInsets.fromLTRB(18, 16, 18, 56),
                  itemCount: filtered.length + 2,
                  itemBuilder: (context, index) {
                    if (index == 0) {
                      return Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(
                            'Health overview',
                            style: theme.textTheme.headlineMedium?.copyWith(
                              color: colors.onSurface,
                              fontWeight: FontWeight.w800,
                              letterSpacing: -0.4,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            'Manage your family’s medical documents',
                            style: theme.textTheme.bodyMedium?.copyWith(
                              color: colors.onSurfaceVariant,
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                          const SizedBox(height: 14),
                          Wrap(
                            alignment: WrapAlignment.spaceBetween,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            spacing: 10,
                            runSpacing: 10,
                            children: [
                              if (_patients.isNotEmpty)
                                _patientDropdown(context),
                              if (_selectedPatient != null)
                                Material(
                                  color: colors.secondary,
                                  borderRadius: BorderRadius.circular(12),
                                  clipBehavior: Clip.antiAlias,
                                  child: InkWell(
                                    onTap: () =>
                                        _openInsights(_selectedPatient!),
                                    child: Padding(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 14,
                                        vertical: 11,
                                      ),
                                      child: Row(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Icon(
                                            Icons.auto_graph_rounded,
                                            size: 18,
                                            color: colors.onSurface,
                                          ),
                                          const SizedBox(width: 7),
                                          Text(
                                            'View Health Summary',
                                            style: TextStyle(
                                              color: colors.onSurface,
                                              fontWeight: FontWeight.w700,
                                              fontSize: 13.5,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                          const SizedBox(height: 14),
                          TextField(
                            controller: _searchController,
                            decoration: const InputDecoration(
                              hintText: 'Search records, hospitals, patients',
                              prefixIcon: Icon(Icons.search_rounded),
                              isDense: true,
                            ),
                            onChanged: (v) => setState(() => _search = v),
                          ),
                          if (_loading && _loadedOnce)
                            const Padding(
                              padding: EdgeInsets.only(top: 10),
                              child: LinearProgressIndicator(),
                            ),
                          if (_loading && !_loadedOnce)
                            const Padding(
                              padding: EdgeInsets.all(20),
                              child: Center(child: CircularProgressIndicator()),
                            ),
                          if (_error != null) ...[
                            const SizedBox(height: 8),
                            if (_loadedOnce)
                              const Text(
                                'Unable to refresh. Showing previously loaded records.',
                              ),
                            Text(
                              _error!,
                              style: TextStyle(color: colors.error),
                            ),
                            TextButton(
                              onPressed: _loading
                                  ? null
                                  : () => _load(forceRefresh: true),
                              child: const Text('Retry loading records'),
                            ),
                          ],
                          const SizedBox(height: 16),
                          Row(
                            children: [
                              Expanded(
                                child: Text(
                                  'Record categories',
                                  style: theme.textTheme.titleLarge?.copyWith(
                                    color: colors.onSurface,
                                    fontWeight: FontWeight.w800,
                                    fontSize: 20,
                                  ),
                                ),
                              ),
                              TextButton(
                                onPressed: () =>
                                    setState(() => _category = null),
                                child: Text(
                                  'View all',
                                  style: TextStyle(
                                    color: colors.onSurface,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 4),
                          LayoutBuilder(
                            builder: (context, constraints) => Wrap(
                              spacing: 12,
                              runSpacing: 12,
                              children: [
                                for (final category in [
                                  'Lab Reports',
                                  'Prescriptions',
                                  'Scans & X-rays',
                                  'Other Records',
                                ])
                                  SizedBox(
                                    width: (constraints.maxWidth - 12) / 2,
                                    child: Container(
                                      decoration: BoxDecoration(
                                        color: colors.surface,
                                        borderRadius: BorderRadius.circular(16),
                                        border: Border.all(
                                          color: _category == category
                                              ? colors.primary
                                              : (dark
                                                    ? colors.outlineVariant
                                                    : colors.outlineVariant
                                                          .withValues(
                                                            alpha: 0.75,
                                                          )),
                                          width: _category == category
                                              ? 1.6
                                              : 1.0,
                                        ),
                                        boxShadow: [
                                          BoxShadow(
                                            color: Colors.black.withValues(
                                              alpha: dark ? 0.2 : 0.03,
                                            ),
                                            blurRadius: 10,
                                            offset: const Offset(0, 3),
                                          ),
                                        ],
                                      ),
                                      clipBehavior: Clip.antiAlias,
                                      child: InkWell(
                                        borderRadius: BorderRadius.circular(16),
                                        onTap: () => setState(
                                          () =>
                                              _category = _category == category
                                              ? null
                                              : category,
                                        ),
                                        child: Padding(
                                          padding: const EdgeInsets.all(14),
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Icon(
                                                category == 'Lab Reports'
                                                    ? Icons.science_outlined
                                                    : category ==
                                                          'Prescriptions'
                                                    ? Icons.medication_outlined
                                                    : category ==
                                                          'Scans & X-rays'
                                                    ? Icons
                                                          .document_scanner_outlined
                                                    : Icons.folder_outlined,
                                                size: 26,
                                                color: peachIcon,
                                              ),
                                              const SizedBox(height: 8),
                                              Text(
                                                category,
                                                style: theme
                                                    .textTheme
                                                    .titleSmall
                                                    ?.copyWith(
                                                      color: colors.onSurface,
                                                      fontWeight:
                                                          FontWeight.w800,
                                                    ),
                                              ),
                                              const SizedBox(height: 2),
                                              Text(
                                                _loading && !_loadedOnce
                                                    ? 'Loading…'
                                                    : (() {
                                                        final matchLabel =
                                                            category ==
                                                                'Other Records'
                                                            ? 'Other'
                                                            : category;
                                                        final count = memberRecords
                                                            .where(
                                                              (r) =>
                                                                  r.categoryLabel ==
                                                                  matchLabel,
                                                            )
                                                            .length;
                                                        return '$count ${count == 1 ? 'record' : 'records'}';
                                                      })(),
                                                style: theme.textTheme.bodySmall
                                                    ?.copyWith(
                                                      color: colors
                                                          .onSurfaceVariant,
                                                      fontWeight:
                                                          FontWeight.w500,
                                                    ),
                                              ),
                                            ],
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 22),
                          Text(
                            'All records',
                            style: theme.textTheme.titleLarge?.copyWith(
                              color: colors.onSurface,
                              fontWeight: FontWeight.w800,
                              fontSize: 20,
                            ),
                          ),
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 8,
                            runSpacing: 8,
                            children: [
                              for (final order in ['All', 'Recent', 'Oldest'])
                                ChoiceChip(
                                  label: Text(
                                    order,
                                    style: TextStyle(
                                      color: colors.onSurface,
                                      fontWeight: _order == order
                                          ? FontWeight.w800
                                          : FontWeight.w600,
                                    ),
                                  ),
                                  selected: _order == order,
                                  selectedColor: colors.secondary,
                                  backgroundColor: colors.surface,
                                  side: BorderSide(
                                    color: _order == order
                                        ? Colors.transparent
                                        : colors.outlineVariant,
                                  ),
                                  onSelected: (_) =>
                                      setState(() => _order = order),
                                ),
                            ],
                          ),
                          const SizedBox(height: 12),
                          if (!_loading && _error == null && filtered.isEmpty)
                            const Padding(
                              padding: EdgeInsets.symmetric(vertical: 24),
                              child: Text(
                                'No records found. Add a laboratory report to get started.',
                                textAlign: TextAlign.center,
                              ),
                            ),
                        ],
                      );
                    }
                    if (index == filtered.length + 1) {
                      return Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          if (_records.length == 100)
                            const Padding(
                              padding: EdgeInsets.only(top: 8),
                              child: Text('Showing the latest 100 reports.'),
                            ),
                          const SizedBox(height: 16),
                          SizedBox(
                            height: 54,
                            child: FilledButton.icon(
                              onPressed:
                                  _openingUpload || (_loading && !_loadedOnce)
                                  ? null
                                  : _upload,
                              icon: const Icon(Icons.add_rounded, size: 22),
                              label: const Text('Add New Health record'),
                            ),
                          ),
                        ],
                      );
                    }
                    return _recordCard(filtered[index - 1]);
                  },
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
