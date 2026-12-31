import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:url_launcher/url_launcher.dart';

import '../records/domain/entities/lab_report.dart';
import '../records/presentation/widgets/lab_document_preview.dart';
import 'family_repository.dart';

class FamilyConnectionsScreen extends StatefulWidget {
  final FamilyRepository repository;
  final bool invite;
  const FamilyConnectionsScreen({
    super.key,
    required this.repository,
    this.invite = false,
  });

  @override
  State<FamilyConnectionsScreen> createState() =>
      _FamilyConnectionsScreenState();
}

class _FamilyConnectionsScreenState extends State<FamilyConnectionsScreen> {
  late Future<List<FamilyConnection>> connections = widget.repository.list();

  void refresh() {
    setState(() {
      connections = widget.repository.list();
    });
  }

  Future<void> open({FamilyConnection? link}) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) =>
            _ConnectionForm(repository: widget.repository, link: link),
      ),
    );
    if (mounted) refresh();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.invite) return _ConnectionForm(repository: widget.repository);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Family connections'),
        actions: [
          IconButton(
            onPressed: refresh,
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh',
          ),
        ],
      ),
      body: FutureBuilder<List<FamilyConnection>>(
        future: connections,
        builder: (context, snapshot) {
          if (snapshot.connectionState != ConnectionState.done) {
            return const Center(child: CircularProgressIndicator());
          }
          if (snapshot.hasError) {
            return Center(
              child: TextButton(
                onPressed: refresh,
                child: const Text('Could not load. Retry'),
              ),
            );
          }
          final rows = snapshot.data!;
          return ListView(
            padding: const EdgeInsets.all(16),
            children: [
              FilledButton.icon(
                onPressed: () => open(),
                icon: const Icon(Icons.person_add_alt_1),
                label: const Text('Invite older adult'),
              ),
              if (rows.isEmpty)
                const Padding(
                  padding: EdgeInsets.all(20),
                  child: Text(
                    'No family connections yet. Invitations sent to your registered mobile appear here.',
                  ),
                ),
              for (final outgoing in [false, true]) ...[
                if (rows.any((item) => item.outgoing == outgoing))
                  Padding(
                    padding: const EdgeInsets.only(top: 20, bottom: 8),
                    child: Text(
                      outgoing
                          ? 'People you invited'
                          : 'Requests for your information',
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                  ),
                for (final link in rows.where(
                  (item) => item.outgoing == outgoing,
                ))
                  Card(
                    child: ListTile(
                      title: Text(link.name),
                      subtitle: Text(link.label),
                      trailing: link.needsReview || link.status == 'approved'
                          ? const Icon(Icons.chevron_right)
                          : null,
                      onTap: link.needsReview || link.status == 'approved'
                          ? () => open(link: link)
                          : null,
                    ),
                  ),
              ],
            ],
          );
        },
      ),
    );
  }
}

class _ConnectionForm extends StatefulWidget {
  final FamilyRepository repository;
  final FamilyConnection? link;
  const _ConnectionForm({required this.repository, this.link});

  @override
  State<_ConnectionForm> createState() => _ConnectionFormState();
}

class _ConnectionFormState extends State<_ConnectionForm> {
  late FamilyConnection? link = widget.link;
  late final selected = <String>{...?(widget.link?.granted)};
  final input = TextEditingController();
  Map<String, dynamic>? invitation;
  bool busy = false;
  String? error;

  @override
  void dispose() {
    input.dispose();
    super.dispose();
  }

  Future<void> run(Future<void> Function() action) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await action();
    } catch (e) {
      if (mounted) {
        setState(() => error = e.toString().replaceFirst('Exception: ', ''));
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> decide(String action) => run(() async {
    await widget.repository.decide(
      link!.id,
      action,
      action == 'approve' ? selected : {},
    );
    if (mounted) Navigator.pop(context);
  });

  Future<void> share(bool sms) => run(() async {
    final phone = invitation!['phone'] as String;
    final message =
        'Open Elder Care and go to Profile → Family connections. '
        'Your invitation code is ${invitation!['code']}. It expires in 24 hours.';
    final url = sms
        ? Uri.parse('sms:$phone?body=${Uri.encodeComponent(message)}')
        : Uri.https('wa.me', '/${phone.substring(1)}', {'text': message});
    if (!await launchUrl(url, mode: LaunchMode.externalApplication)) {
      throw Exception(
        'Could not open the messaging app. Copy the code instead.',
      );
    }
  });

  @override
  Widget build(BuildContext context) {
    final current = link;
    final sent = invitation;
    final outgoing = current?.outgoing == true;
    final approved = current?.status == 'approved';
    return Scaffold(
      appBar: AppBar(
        title: Text(current == null ? 'Invite older adult' : current.name),
      ),
      body: ListView(
        padding: const EdgeInsets.all(20),
        children: [
          if (sent != null) ...[
            const Text(
              'Send the invitation code to the intended recipient. It expires in 24 hours.',
            ),
            const SizedBox(height: 16),
            SelectableText(
              sent['code'],
              style: Theme.of(context).textTheme.headlineSmall,
            ),
            TextButton.icon(
              onPressed: () =>
                  Clipboard.setData(ClipboardData(text: sent['code'])),
              icon: const Icon(Icons.copy),
              label: const Text('Copy code'),
            ),
            OutlinedButton(
              onPressed: busy ? null : () => share(true),
              child: const Text('Open SMS draft'),
            ),
            OutlinedButton(
              onPressed: busy ? null : () => share(false),
              child: const Text('Open WhatsApp draft'),
            ),
            const Text(
              'Send the message in your messaging app. Access begins only after approval.',
            ),
          ] else if (current?.status == 'pending') ...[
            Text(
              '${current!.name} invited you to share your health information.',
            ),
            const SizedBox(height: 12),
            TextField(
              controller: input,
              enabled: !busy,
              autocorrect: false,
              enableSuggestions: false,
              textCapitalization: TextCapitalization.characters,
              decoration: const InputDecoration(labelText: 'Invitation code'),
            ),
            FilledButton(
              onPressed: busy
                  ? null
                  : () => run(() async {
                      final verified = await widget.repository.verify(
                        current.id,
                        input.text,
                      );
                      if (mounted) {
                        setState(() {
                          link = verified;
                          input.clear();
                        });
                      }
                    }),
              child: const Text('Verify code'),
            ),
          ] else if (outgoing) ...[
            Text(current!.label),
            for (final scope in current.granted)
              ListTile(
                title: Text(familyPermissions[scope]!),
                trailing: const Icon(Icons.chevron_right),
                onTap: () => Navigator.push<void>(
                  context,
                  MaterialPageRoute(
                    builder: (_) => _SharedData(
                      repository: widget.repository,
                      link: current,
                      scope: scope,
                    ),
                  ),
                ),
              ),
          ] else ...[
            if (current == null) ...[
              TextField(
                controller: input,
                enabled: !busy,
                keyboardType: TextInputType.phone,
                decoration: const InputDecoration(
                  labelText: 'Older adult’s mobile number',
                ),
              ),
              const SizedBox(height: 16),
              const Text('Request access to their own Elder Care profile.'),
            ] else
              Text(
                approved
                    ? 'Manage what ${current.name} can access.'
                    : 'Choose what ${current.name} can access from your own profile.',
              ),
            for (final scope in familyPermissions.keys)
              if (current == null || current.requested.contains(scope))
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(familyPermissions[scope]!),
                  value: selected.contains(scope),
                  onChanged: busy
                      ? null
                      : (checked) => setState(() {
                          if (checked == true) {
                            selected.add(scope);
                          } else {
                            selected.remove(scope);
                          }
                        }),
                ),
            FilledButton(
              onPressed: busy || selected.isEmpty
                  ? null
                  : current == null
                  ? () => run(() async {
                      final created = await widget.repository.invite(
                        input.text,
                        selected,
                      );
                      if (mounted) {
                        setState(() {
                          invitation = created;
                          input.clear();
                        });
                      }
                    })
                  : () => decide('approve'),
              child: Text(
                current == null
                    ? 'Create invitation'
                    : approved
                    ? 'Save permissions'
                    : 'Approve selected',
              ),
            ),
            if (current != null)
              TextButton(
                onPressed: busy
                    ? null
                    : () => decide(approved ? 'revoke' : 'decline'),
                child: Text(approved ? 'Revoke access' : 'Decline'),
              ),
          ],
          if (busy) const LinearProgressIndicator(),
          if (error != null)
            Text(
              error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
        ],
      ),
    );
  }
}

class _SharedData extends StatefulWidget {
  final FamilyRepository repository;
  final FamilyConnection link;
  final String scope;
  const _SharedData({
    required this.repository,
    required this.link,
    required this.scope,
  });

  @override
  State<_SharedData> createState() => _SharedDataState();
}

class _SharedDataState extends State<_SharedData> {
  late Future<Map<String, dynamic>> data = widget.repository.shared(
    widget.link.id,
    widget.scope,
  );
  bool busy = false;

  Future<void> fileAction([String? id]) async {
    if (busy) return;
    setState(() => busy = true);
    try {
      if (id != null) {
        final file = await widget.repository.document(widget.link.id, id);
        if (mounted) {
          await Navigator.push<void>(
            context,
            MaterialPageRoute(
              builder: (_) => Scaffold(
                appBar: AppBar(title: const Text('Shared document')),
                body: LabDocumentPreview(document: file),
              ),
            ),
          );
        }
      } else {
        final selection = await FilePicker.pickFiles(
          type: FileType.custom,
          allowedExtensions: ['pdf', 'png', 'jpg', 'jpeg'],
        );
        if (selection.isEmpty || !mounted) return;
        final file = selection.single;
        if (await file.xFile.length() > LabDocument.maxBytes) {
          throw const FormatException('The document must be 10 MB or smaller.');
        }
        await widget.repository.upload(
          widget.link.id,
          LabDocument(name: file.name, bytes: await file.readAsBytes()),
        );
        if (mounted) {
          ScaffoldMessenger.of(
            context,
          ).showSnackBar(const SnackBar(content: Text('Document uploaded.')));
        }
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text(e.toString())));
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final title = familyPermissions[widget.scope]!;
    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: widget.scope == 'upload'
          ? Center(
              child: FilledButton(
                onPressed: busy ? null : () => fileAction(),
                child: const Text('Choose PDF or photo'),
              ),
            )
          : FutureBuilder<Map<String, dynamic>>(
              future: data,
              builder: (context, snapshot) {
                if (snapshot.connectionState != ConnectionState.done) {
                  return const Center(child: CircularProgressIndicator());
                }
                if (snapshot.hasError) {
                  return Center(child: Text(snapshot.error.toString()));
                }
                final details = snapshot.data!;
                if (widget.scope == 'emergency') {
                  return ListView(
                    padding: const EdgeInsets.all(20),
                    children: [
                      Text(
                        'Blood group: ${details['blood_group'] ?? 'Not recorded'}',
                      ),
                      Text(
                        'Allergies: ${(details['allergies'] as List).join(', ')}',
                      ),
                      Text(
                        'Conditions: ${(details['conditions'] as List).join(', ')}',
                      ),
                      Text(
                        'Profile updated: ${details['updated_at']?.toString().split('T').first ?? 'Unknown'}',
                      ),
                    ],
                  );
                }
                final reports = details['reports'] as List;
                if (reports.isEmpty) {
                  return const Center(child: Text('No shared reports yet.'));
                }
                return ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    if (widget.scope == 'history' || widget.scope == 'overview')
                      const Padding(
                        padding: EdgeInsets.only(bottom: 12),
                        child: Text(
                          'Shared raw records may include unverified uploads and are not clinical analysis.',
                        ),
                      ),
                    for (final item in reports)
                      Card(
                        child: Column(
                          children: [
                            ListTile(
                              title: Text(item['name']),
                              subtitle: Text(
                                '${item['date'] ?? 'Uploaded ${item['uploaded_at'].toString().split('T').first}'} · ${item['source'] ?? 'User upload'}',
                              ),
                              trailing: item['id'] != null
                                  ? const Icon(Icons.open_in_new)
                                  : null,
                              onTap: item['id'] == null || busy
                                  ? null
                                  : () => fileAction(item['id']),
                            ),
                            for (final reading
                                in (item['readings'] as List? ?? []))
                              ListTile(
                                title: Text(reading['name']),
                                subtitle: Text(
                                  '${reading['value'] ?? 'Unavailable'} ${reading['unit'] ?? ''}',
                                ),
                              ),
                          ],
                        ),
                      ),
                  ],
                );
              },
            ),
    );
  }
}
