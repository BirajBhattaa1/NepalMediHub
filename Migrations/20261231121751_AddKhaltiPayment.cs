using Microsoft.EntityFrameworkCore.Migrations;

#nullable disable

namespace NepalMediHub.Migrations
{
    /// <inheritdoc />
    public partial class AddKhaltiPayment : Migration
    {
        /// <inheritdoc />
        protected override void Up(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.AddColumn<int>(
                name: "Attempt",
                table: "Payments",
                type: "int",
                nullable: false,
                defaultValue: 0);

            migrationBuilder.AddColumn<string>(
                name: "KhaltiPidx",
                table: "Payments",
                type: "nvarchar(60)",
                maxLength: 60,
                nullable: true);

            migrationBuilder.AddColumn<string>(
                name: "KhaltiUrl",
                table: "Payments",
                type: "nvarchar(400)",
                maxLength: 400,
                nullable: true);
        }

        /// <inheritdoc />
        protected override void Down(MigrationBuilder migrationBuilder)
        {
            migrationBuilder.DropColumn(
                name: "Attempt",
                table: "Payments");

            migrationBuilder.DropColumn(
                name: "KhaltiPidx",
                table: "Payments");

            migrationBuilder.DropColumn(
                name: "KhaltiUrl",
                table: "Payments");
        }
    }
}
