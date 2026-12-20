/* hello_world.c - downloaded from FileBarn
 * Compile and run it in the Code screen with F9.
 */
#include <stdio.h>

int main(void)
{
    char name[50];

    printf("Hello, World!\n");
    printf("What is your name? ");
    if (scanf("%49s", name) == 1)
        printf("Welcome to RobCo Net, %s!\n", name);
    return 0;
}
