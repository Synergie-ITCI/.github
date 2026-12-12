<?php
// Read and write the database through the running application's own models.
require '/var/www/html/vendor/autoload.php';
$app = require '/var/www/html/bootstrap/app.php';
$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();

$user = App\Models\User::where('email', 'rehearsal.one@example.invalid')->firstOrFail();
App\Models\SsoProject::where('project_key', 'scholarship-ops-intelligence')->firstOrFail();
$user->forceFill(['name' => 'Rehearsal One'])->save();
(new App\Models\LoginLog())->forceFill(['user_id' => $user->id, 'email' => $user->email, 'status' => 'success'])->save();
echo "probe-ok\n";
