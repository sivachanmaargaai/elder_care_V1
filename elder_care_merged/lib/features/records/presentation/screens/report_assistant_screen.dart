import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../../app/theme/dashboard_colors.dart';
import '../../../../core/config/api_config.dart';
import '../../../../core/constants/app_dimensions.dart';
import '../../../../core/constants/app_spacing.dart';
import '../../data/repositories/lab_report_api_repository.dart';
import '../../domain/entities/lab_report.dart';
import '../../domain/entities/report_chat.dart';
import '../widgets/record_page_style.dart';
import '../widgets/report_chat_message_view.dart';

/// Dedicated full-screen page for strictly report-scoped AI Q&A.
class ReportAssistantScreen extends StatefulWidget {
  final LabReportApiRepository repository;
  final PatientChoice initialPatient;
  final List<PatientChoice> patients;
  final bool initialPocMode;
  final List<String> starterQuestions;

  const ReportAssistantScreen({
    super.key,
    required this.repository,
    required this.initialPatient,
    this.patients = const [],
    this.initialPocMode = false,
    this.starterQuestions = const [],
  });

  @override
  State<ReportAssistantScreen> createState() => _ReportAssistantScreenState();
}

class _ChatBubbleEntry {
  final ReportChatRole role;
  final String text;
  final String? answerKind;
  final bool syntheticTestOnly;
  final List<dynamic> evidence;

  const _ChatBubbleEntry({
    required this.role,
    required this.text,
    this.answerKind,
    this.syntheticTestOnly = false,
    this.evidence = const [],
  });

  bool get isUser => role == ReportChatRole.user;
  bool get isOutOfScope => answerKind == 'out_of_scope';
  bool get isUrgent => answerKind == 'urgent';
  bool get isClarification => answerKind == 'clarification';
  bool get isUnavailable => answerKind == 'unavailable';
}

final _standaloneSyntheticNoticeRe = RegExp(
  r'\s*\(?these are synthetic software[- ]test results[^.\n)]*\)?\.?',
  caseSensitive: false,
);

String _formatAssistantDisplayText(String raw) {
  if (!ApiConfig.cleanDemoUi) return raw;
  final stripped = raw
      .replaceAll(_standaloneSyntheticNoticeRe, '')
      .replaceAll(RegExp(r'\n{3,}'), '\n\n')
      .replaceAll(RegExp(r'[ \t]+\n'), '\n')
      .trim();
  return stripped.isEmpty ? raw : stripped;
}

class _ReportAssistantScreenState extends State<ReportAssistantScreen> {
  final _controller = TextEditingController();
  final _scrollController = ScrollController();
  final List<_ChatBubbleEntry> _messages = [];

  late PatientChoice _patient;
  late bool _pocMode;
  bool _sending = false;
  String? _inlineError;
  bool _offerPocRetry = false;
  String? _pendingRetryMessage;
  String? _conversationId;
  bool _historyReady = true;
  int _loadGeneration = 0;

  void _applyMessages(List<Map<String, dynamic>> messages) {
    _messages
      ..clear()
      ..addAll(
        messages.map(
          (row) => _ChatBubbleEntry(
            role: row['role'] == 'user'
                ? ReportChatRole.user
                : ReportChatRole.assistant,
            text: row['content'] as String,
            answerKind: row['answer_kind'] as String?,
            evidence: row['evidence'] is List
                ? List<dynamic>.from(row['evidence'] as List)
                : const [],
          ),
        ),
      );
  }

  Future<void> _openSavedChat(String chatId) async {
    if (_sending) return;
    final generation = ++_loadGeneration;
    setState(() {
      _sending = true;
      _historyReady = false;
      if (_conversationId != chatId) {
        _messages.clear();
        _controller.clear();
      }
      _conversationId = chatId;
      _inlineError = null;
      _pendingRetryMessage = null;
      _offerPocRetry = false;
    });
    try {
      final messages = await widget.repository.loadPatientChatMessages(chatId);
      if (!mounted || generation != _loadGeneration) return;
      setState(() {
        _applyMessages(messages);
        _controller.clear();
        _historyReady = true;
      });
      _scrollToBottom();
    } catch (error) {
      if (mounted && generation == _loadGeneration) {
        setState(() => _inlineError = labErrorMessage(error));
      }
    } finally {
      if (mounted && generation == _loadGeneration) {
        setState(() => _sending = false);
      }
    }
  }

  Future<void> _showHistory() async {
    if (_sending) return;
    setState(() => _sending = true);
    List<Map<String, dynamic>> conversations = [];
    try {
      conversations = await widget.repository.listPatientChats(
        _patient.id,
        _pocMode,
      );
    } catch (error) {
      if (mounted) setState(() => _inlineError = labErrorMessage(error));
      return;
    } finally {
      if (mounted) setState(() => _sending = false);
    }
    if (!mounted) return;
    final id = await showModalBottomSheet<String>(
      context: context,
      builder: (sheet) => StatefulBuilder(
        builder: (sheetCtx, setSheetState) => SafeArea(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text(
                'Chat history',
                style: Theme.of(sheetCtx).textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 8),
              if (conversations.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 16),
                  child: Text('No saved conversations.'),
                ),
              for (final chat in conversations)
                ListTile(
                  title: Text(chat['title'] as String),
                  subtitle: Text(
                    '${chat['turn_count']} exchanges · ${chat['updated_at']}',
                  ),
                  onTap: () => Navigator.pop(sheet, chat['id'] as String),
                  trailing: IconButton(
                    tooltip: 'Delete conversation',
                    icon: Icon(
                      Icons.delete_outline_rounded,
                      color: Theme.of(sheetCtx).colorScheme.error,
                    ),
                    onPressed: () async {
                      final chatId = chat['id'] as String;
                      final ok = await showDialog<bool>(
                        context: sheetCtx,
                        builder: (d) => AlertDialog(
                          title: const Text('Delete conversation?'),
                          content: const Text(
                            'This permanently removes this saved chat.',
                          ),
                          actions: [
                            TextButton(
                              onPressed: () => Navigator.pop(d, false),
                              child: const Text('Cancel'),
                            ),
                            FilledButton(
                              style: FilledButton.styleFrom(
                                backgroundColor: Theme.of(d).colorScheme.error,
                                foregroundColor:
                                    Theme.of(d).colorScheme.onError,
                              ),
                              onPressed: () => Navigator.pop(d, true),
                              child: const Text('Delete'),
                            ),
                          ],
                        ),
                      );
                      if (ok != true || !mounted) return;
                      try {
                        await widget.repository.deletePatientChat(chatId);
                        if (!mounted) return;
                        if (sheetCtx.mounted) {
                          setSheetState(() {
                            conversations.removeWhere((c) => c['id'] == chatId);
                          });
                        }
                        if (_conversationId == chatId) {
                          _clearConversation();
                        }
                      } catch (error) {
                        if (mounted) {
                          ScaffoldMessenger.of(context)
                            ..hideCurrentSnackBar()
                            ..showSnackBar(
                              SnackBar(content: Text(labErrorMessage(error))),
                            );
                        }
                      }
                    },
                  ),
                ),
            ],
          ),
        ),
      ),
    );
    if (mounted && id != null) await _openSavedChat(id);
  }

  @override
  void initState() {
    super.initState();
    _patient = widget.initialPatient;
    _pocMode = ApiConfig.cleanDemoUi ? true : widget.initialPocMode;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        widget.repository.selectPatient(_patient.id);
      }
    });
  }

  @override
  void dispose() {
    _controller.dispose();
    _scrollController.dispose();
    super.dispose();
  }

  void _selectPatient(PatientChoice next) {
    if (next.id == _patient.id) return;
    // Start a fresh conversation for the new profile and discard any in-flight
    // responses tied to the previous profile.
    _loadGeneration++;
    setState(() {
      _patient = next;
      _conversationId = null;
      _historyReady = true;
      _sending = false;
      _messages.clear();
      _controller.clear();
      _inlineError = null;
      _pendingRetryMessage = null;
      _offerPocRetry = false;
    });
    widget.repository.selectPatient(next.id);
  }

  void _clearConversation() {
    _loadGeneration++;
    setState(() {
      _conversationId = null;
      _historyReady = true;
      _sending = false;
      _messages.clear();
      _controller.clear();
      _inlineError = null;
      _pendingRetryMessage = null;
      _offerPocRetry = false;
    });
  }

  void _scrollToBottom() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scrollController.hasClients) return;
      _scrollController.animateTo(
        _scrollController.position.maxScrollExtent,
        duration: const Duration(milliseconds: 220),
        curve: Curves.easeOut,
      );
    });
  }

  Future<void> _sendMessage(
    String rawText, {
    bool isRetry = false,
    bool? pocOverride,
  }) async {
    final question = rawText.trim();
    if (question.isEmpty || _sending || !_historyReady) return;
    // Changing between standard and POC uses a separate conversation.
    if (pocOverride != null && pocOverride != _pocMode) {
      _pocMode = pocOverride;
      _clearConversation();
    }
    final previousCount = _messages.length;
    final generation = _loadGeneration;
    final patientId = _patient.id;
    final pocMode = _pocMode;
    setState(() {
      _sending = true;
      _inlineError = null;
      _offerPocRetry = false;
      _pendingRetryMessage = null;
      _controller.clear();
      _messages.add(
        _ChatBubbleEntry(role: ReportChatRole.user, text: question),
      );
    });
    _scrollToBottom();

    try {
      final chatId =
          _conversationId ??
          await widget.repository.createPatientChat(patientId, pocMode);
      if (!mounted || generation != _loadGeneration) return;
      _conversationId = chatId;
      final turn = await widget.repository.sendPatientChatMessage(
        patientId: patientId,
        chatId: chatId,
        message: question,
      );
      if (!mounted || generation != _loadGeneration) return;
      final assistant = turn['assistant_message'] as Map;
      setState(() {
        _messages.add(
          _ChatBubbleEntry(
            role: ReportChatRole.assistant,
            text: assistant['content'] as String,
            answerKind: assistant['answer_kind'] as String?,
            syntheticTestOnly: turn['synthetic_test_only'] == true,
            evidence: assistant['evidence'] is List
                ? List<dynamic>.from(assistant['evidence'] as List)
                : const [],
          ),
        );
      });
      _scrollToBottom();
    } catch (error) {
      if (!mounted || generation != _loadGeneration) return;
      // Reconcile with saved messages before offering a retry. A lost
      // response may occur after the backend commits the turn.
      var reconciled = false;
      var savedQuestion = false;
      final id = _conversationId;
      if (id == null) {
        // Conversation was never created, so no turn could have been saved.
        reconciled = true;
      } else {
        try {
          final messages = await widget.repository.loadPatientChatMessages(id);
          if (!mounted || generation != _loadGeneration) return;
          savedQuestion =
              messages.length >= previousCount + 2 &&
              messages[previousCount]['role'] == 'user' &&
              messages[previousCount]['content'] == question;
          setState(() => _applyMessages(messages));
          reconciled = true;
        } catch (_) {
          // Require history reload if the server status is uncertain.
        }
      }
      if (!mounted || generation != _loadGeneration) return;
      if (!savedQuestion) {
        setState(() {
          if (id == null && _messages.length > previousCount) {
            _messages.removeRange(previousCount, _messages.length);
          } else if (!reconciled && _messages.length > previousCount) {
            _messages.removeRange(previousCount, _messages.length);
          }
          _controller.text = question;
          _historyReady = reconciled;
          _pendingRetryMessage =
              reconciled &&
                  !(error is ReportChatException &&
                      (error.statusCode == 401 ||
                          error.statusCode == 413 ||
                          error.statusCode == 422))
              ? question
              : null;
          _offerPocRetry =
              reconciled &&
              !_pocMode &&
              error is ReportChatException &&
              error.statusCode == 409 &&
              (error.message.contains('not authorized') ||
                  error.message.contains('No eligible'));
          _inlineError = reconciled
              ? labErrorMessage(error)
              : 'Chat status could not be confirmed. Reload chat history before retrying.';
        });
      }
    } finally {
      if (mounted && generation == _loadGeneration) {
        setState(() => _sending = false);
      }
    }
  }

  void _copyReply(String text) {
    Clipboard.setData(ClipboardData(text: text));
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        const SnackBar(content: Text('Answer copied to clipboard.')),
      );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final availablePatients = widget.patients
        .where((p) => p.id.isNotEmpty)
        .toList();
    final canSwitchPatient = availablePatients.length > 1 && !_sending;

    return RecordPageStyle(
      child: Scaffold(
        appBar: AppBar(
          leadingWidth: 44,
          titleSpacing: 0,
          title: Row(
            children: [
              Container(
                width: 32,
                height: 32,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  gradient: const LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [Color(0xFF5D2EA8), Color(0xFF2B2E83)],
                  ),
                  border: Border.all(color: const Color(0xFF3EF3D2), width: 1.5),
                ),
                child: const Icon(
                  Icons.auto_awesome_rounded,
                  color: Colors.white,
                  size: 16,
                ),
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      'Report Assistant',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    if (canSwitchPatient)
                      PopupMenuButton<PatientChoice>(
                        tooltip: 'Switch patient',
                        onSelected: (next) {
                          Tooltip.dismissAllToolTips();
                          _selectPatient(next);
                        },
                        itemBuilder: (_) => [
                          for (final p in availablePatients)
                            PopupMenuItem<PatientChoice>(
                              value: p,
                              child: Text(p.label),
                            ),
                        ],
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Flexible(
                              child: Text(
                                '${_patient.name} · Uploaded reports',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: colors.primary,
                                  fontWeight: FontWeight.w600,
                                  fontSize: 11.5,
                                ),
                              ),
                            ),
                            Icon(
                              Icons.arrow_drop_down,
                              size: 16,
                              color: colors.primary,
                            ),
                          ],
                        ),
                      )
                    else
                      Text(
                        '${_patient.name} · Uploaded reports',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurfaceVariant,
                          fontSize: 11.5,
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
          actions: [
            IconButton(
              tooltip: 'Saved chats',
              visualDensity: VisualDensity.compact,
              constraints: const BoxConstraints(minWidth: 40, minHeight: 40),
              padding: EdgeInsets.zero,
              onPressed: _sending ? null : _showHistory,
              icon: const Icon(Icons.history),
            ),
            if (!ApiConfig.cleanDemoUi)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 2),
                child: FilterChip(
                  label: const Text('POC'),
                  selected: _pocMode,
                  visualDensity: VisualDensity.compact,
                  materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  labelPadding: const EdgeInsets.symmetric(horizontal: 4),
                  onSelected: _sending
                      ? null
                      : (value) {
                          _pocMode = value;
                          _clearConversation();
                        },
                ),
              ),
            if (_messages.isNotEmpty || !_historyReady)
              IconButton(
                tooltip: 'New conversation',
                visualDensity: VisualDensity.compact,
                constraints: const BoxConstraints(minWidth: 40, minHeight: 40),
                padding: EdgeInsets.zero,
                onPressed: _sending ? null : _clearConversation,
                icon: const Icon(Icons.refresh_rounded),
              ),
          ],
        ),
        body: SafeArea(
          child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 720),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _ScopeBanner(patientName: _patient.name),
                  Expanded(
                    child: ListView(
                      controller: _scrollController,
                      padding: const EdgeInsets.symmetric(
                        horizontal: AppSpacing.lg,
                        vertical: AppSpacing.md,
                      ),
                      children: [
                        if (_messages.isEmpty)
                          _WelcomeCard(patientName: _patient.name),
                        for (final entry in _messages)
                          _MessageBubble(
                            entry: entry,
                            onCopy: entry.isUser
                                ? null
                                : () => _copyReply(
                                    _formatAssistantDisplayText(entry.text),
                                  ),
                          ),
                        if (_sending) const _TypingBubble(),
                        if (_inlineError != null)
                          _ErrorBanner(
                            message: _inlineError!,
                            offerPocRetry: _offerPocRetry,
                            onRetry: _pendingRetryMessage == null || _sending
                                ? null
                                : () => _sendMessage(
                                    _pendingRetryMessage!,
                                    isRetry: true,
                                  ),
                            onRetryPoc: !_offerPocRetry || _sending ||
                                    _pendingRetryMessage == null
                                ? null
                                : () => _sendMessage(
                                    _pendingRetryMessage!,
                                    isRetry: true,
                                    pocOverride: true,
                                  ),
                          ),
                        if (!_historyReady && !_sending)
                          TextButton(
                            onPressed: () =>
                                _openSavedChat(_conversationId!),
                            child: const Text('Reload chat history'),
                          ),
                      ],
                    ),
                  ),
                  _ComposerBar(
                    controller: _controller,
                    sending: _sending || !_historyReady,
                    onSend: () => _sendMessage(_controller.text),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ScopeBanner extends StatelessWidget {
  final String patientName;

  const _ScopeBanner({required this.patientName});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.lg,
        vertical: AppSpacing.sm,
      ),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHighest.withValues(alpha: 0.65),
        border: Border(bottom: BorderSide(color: colors.outlineVariant)),
      ),
      child: Row(
        children: [
          Icon(
            Icons.verified_user_outlined,
            size: 16,
            color: colors.onSurfaceVariant,
          ),
          const SizedBox(width: AppSpacing.sm),
          Expanded(
            child: Text(
              'Answers strictly from $patientName’s analyzed lab reports · No diagnoses or prescriptions',
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _WelcomeCard extends StatelessWidget {
  final String patientName;

  const _WelcomeCard({required this.patientName});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Container(
      margin: const EdgeInsets.only(bottom: AppSpacing.md),
      padding: const EdgeInsets.all(AppSpacing.lg),
      decoration: BoxDecoration(
        color: colors.surface,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: colors.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(
                  color: colors.secondary,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(
                  Icons.volunteer_activism_rounded,
                  color: colors.primary,
                  size: 21,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Here to help with $patientName’s reports',
                      style: theme.textTheme.titleSmall?.copyWith(
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    Text(
                      'Plain, verified explanations from saved reports',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            'Ask gently about any reading, see how values changed across reports, or prepare thoughtful questions to share with your doctor.',
            style: theme.textTheme.bodyMedium?.copyWith(
              color: colors.onSurfaceVariant,
              height: 1.5,
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              for (final item in const [
                (Icons.menu_book_outlined, 'Simple words'),
                (Icons.history_outlined, 'Saved conversations'),
                (Icons.medical_services_outlined, 'Doctor questions'),
              ])
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                  decoration: BoxDecoration(
                    color: colors.secondary.withValues(alpha: 0.75),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(item.$1, size: 14, color: colors.primary),
                      const SizedBox(width: 5),
                      Text(
                        item.$2,
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: colors.onSurface,
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

class _MessageBubble extends StatelessWidget {
  final _ChatBubbleEntry entry;
  final VoidCallback? onCopy;

  const _MessageBubble({required this.entry, this.onCopy});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final isDark = theme.brightness == Brightness.dark;
    final isUser = entry.isUser;

    final outBg = isDark
        ? DashboardColors.darkUpcomingBackground
        : DashboardColors.lightUpcomingBackground;
    final outFg = isDark
        ? DashboardColors.darkUpcomingText
        : DashboardColors.lightUpcomingText;

    final (Color bubbleBg, Color borderColor, Color badgeFg, IconData badgeIcon, String badgeLabel) =
        entry.isUrgent
        ? (
            colors.errorContainer.withValues(alpha: isDark ? 0.55 : 0.72),
            colors.error,
            colors.error,
            Icons.emergency_rounded,
            'Urgent health notice',
          )
        : entry.isOutOfScope
        ? (
            outBg,
            outFg.withValues(alpha: 0.35),
            outFg,
            Icons.shield_outlined,
            'Report-only boundary',
          )
        : entry.isClarification
        ? (
            colors.surface,
            colors.primary.withValues(alpha: 0.4),
            colors.primary,
            Icons.help_outline_rounded,
            'Clarification needed',
          )
        : entry.isUnavailable
        ? (
            colors.surface,
            colors.outlineVariant,
            colors.onSurfaceVariant,
            Icons.info_outline_rounded,
            'Not in your reports',
          )
        : (
            colors.surface,
            colors.outlineVariant,
            colors.primary,
            Icons.favorite_outline_rounded,
            'Elder Care Assistant',
          );

    return Align(
      alignment: isUser ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: isUser ? 480 : 620),
        child: Container(
          margin: const EdgeInsets.only(bottom: AppSpacing.md),
          padding: EdgeInsets.all(isUser ? AppSpacing.md : 16),
          decoration: BoxDecoration(
            color: isUser ? colors.primary : bubbleBg,
            borderRadius: BorderRadius.only(
              topLeft: const Radius.circular(20),
              topRight: const Radius.circular(20),
              bottomLeft: Radius.circular(isUser ? 20 : 6),
              bottomRight: Radius.circular(isUser ? 6 : 20),
            ),
            border: isUser
                ? null
                : Border.all(
                    color: borderColor,
                    width: entry.isUrgent ? 1.6 : 1.0,
                  ),
            boxShadow: isUser
                ? null
                : [
                    BoxShadow(
                      color: Colors.black.withValues(
                        alpha: isDark ? 0.18 : 0.03,
                      ),
                      blurRadius: 10,
                      offset: const Offset(0, 3),
                    ),
                  ],
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (!isUser)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    children: [
                      Container(
                        width: 24,
                        height: 24,
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: (entry.isUrgent || entry.isOutOfScope || entry.isClarification)
                              ? badgeFg.withValues(alpha: 0.14)
                              : colors.secondary,
                        ),
                        child: Icon(
                          badgeIcon,
                          size: 13,
                          color: badgeFg,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          badgeLabel,
                          style: theme.textTheme.labelMedium?.copyWith(
                            color: (entry.isUrgent || entry.isOutOfScope || entry.isClarification)
                                ? badgeFg
                                : colors.onSurfaceVariant,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      if (entry.syntheticTestOnly && !ApiConfig.cleanDemoUi)
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: outBg,
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(
                              color: outFg.withValues(alpha: 0.35),
                            ),
                          ),
                          child: Text(
                            'Synthetic test data',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: outFg,
                              fontWeight: FontWeight.w700,
                              fontSize: 10.5,
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              if (isUser)
                SelectableText(
                  entry.text,
                  style: theme.textTheme.bodyLarge?.copyWith(
                    color: colors.onPrimary,
                    height: 1.45,
                  ),
                )
              else
                ReportChatRichContent(
                  text: _formatAssistantDisplayText(entry.text),
                  isOutOfScope: entry.isOutOfScope,
                  showCharts: !entry.isOutOfScope && !entry.isUrgent,
                  evidence: entry.evidence,
                  onCopy: onCopy,
                ),
              if (!isUser && onCopy != null) ...[
                const SizedBox(height: 10),
                Align(
                  alignment: Alignment.centerRight,
                  child: InkWell(
                    borderRadius: BorderRadius.circular(8),
                    onTap: onCopy,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 4,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.copy_outlined,
                            size: 14,
                            color: colors.onSurfaceVariant,
                          ),
                          const SizedBox(width: 5),
                          Text(
                            'Copy answer',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: colors.onSurfaceVariant,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ),
                    ),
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

class _TypingBubble extends StatelessWidget {
  const _TypingBubble();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Align(
      alignment: Alignment.centerLeft,
      child: Container(
        margin: const EdgeInsets.only(bottom: AppSpacing.md),
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.lg,
          vertical: AppSpacing.md,
        ),
        decoration: BoxDecoration(
          color: colors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: colors.outlineVariant),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
            const SizedBox(width: AppSpacing.sm),
            Text(
              'Reviewing your uploaded reports...',
              style: theme.textTheme.bodyMedium?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ErrorBanner extends StatelessWidget {
  final String message;
  final bool offerPocRetry;
  final VoidCallback? onRetry;
  final VoidCallback? onRetryPoc;

  const _ErrorBanner({
    required this.message,
    required this.offerPocRetry,
    this.onRetry,
    this.onRetryPoc,
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Container(
      margin: const EdgeInsets.only(bottom: AppSpacing.md),
      padding: const EdgeInsets.all(AppSpacing.md),
      decoration: BoxDecoration(
        color: colors.errorContainer.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(AppDimensions.radiusMedium),
        border: Border.all(color: colors.error.withValues(alpha: 0.4)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            message,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: colors.onSurface,
              height: 1.4,
            ),
          ),
          if (onRetry != null || (offerPocRetry && onRetryPoc != null)) ...[
            const SizedBox(height: AppSpacing.sm),
            Wrap(
              spacing: AppSpacing.sm,
              children: [
                if (onRetry != null)
                  OutlinedButton(onPressed: onRetry, child: const Text('Retry')),
                if (offerPocRetry && onRetryPoc != null)
                  FilledButton(
                    onPressed: onRetryPoc,
                    child: const Text('Retry in POC Mode'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _ComposerBar extends StatelessWidget {
  final TextEditingController controller;
  final bool sending;
  final VoidCallback onSend;

  const _ComposerBar({
    required this.controller,
    required this.sending,
    required this.onSend,
  });

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.fromLTRB(
        AppSpacing.lg,
        AppSpacing.sm,
        AppSpacing.lg,
        AppSpacing.md,
      ),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border(
          top: BorderSide(color: colors.outlineVariant.withValues(alpha: 0.6)),
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Expanded(
            child: ValueListenableBuilder<TextEditingValue>(
              valueListenable: controller,
              builder: (context, value, _) {
                final len = value.text.length;
                return TextField(
                  controller: controller,
                  readOnly: sending,
                  autofillHints: null,
                  maxLength: 4000,
                  minLines: 1,
                  maxLines: 4,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) {
                    if (!sending) onSend();
                  },
                  decoration: InputDecoration(
                    hintText: 'Ask about your lab results...',
                    filled: true,
                    fillColor: sending
                        ? colors.surfaceContainerHighest.withValues(alpha: 0.6)
                        : colors.surfaceContainerHighest,
                    isDense: true,
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.md,
                      vertical: 12,
                    ),
                    border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(20),
                      borderSide: BorderSide(color: colors.outlineVariant),
                    ),
                    enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(20),
                      borderSide: BorderSide(color: colors.outlineVariant),
                    ),
                    counterText: len >= 3800 ? '$len / 4000' : '',
                  ),
                );
              },
            ),
          ),
          const SizedBox(width: AppSpacing.sm),
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: controller,
            builder: (context, value, _) {
              final canSend = !sending && value.text.trim().isNotEmpty;
              return IconButton.filled(
                tooltip: 'Send question',
                onPressed: canSend ? onSend : null,
                icon: const Icon(Icons.send_rounded),
              );
            },
          ),
        ],
      ),
    );
  }
}
